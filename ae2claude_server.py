"""PyShiftAE bridge server for embedded AE Python."""

import io
import os
import errno
import hashlib
import json
import sys
import socket
import secrets
import threading
import time
from functools import wraps
from concurrent.futures import ThreadPoolExecutor
import traceback
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

import ae_window_placement
from ae_bridge import SECOND_BETA_PORT, installed_bridge_port

_AE_PORT = installed_bridge_port(__file__)
_DYNAMIC_PORT = False
_BETA = Path(__file__).resolve().parents[2].name.casefold() == "adobe after effects (beta)"
BRIDGE_VERSION = "5.6.0"
_JSX_ERROR_KEY = "__ae2claude_error__"
_EXECUTION_LOCK = threading.Lock()
_EXECUTION_STATE = {"startedAt": None, "completed": 0, "busyRejected": 0}
_MAX_REQUEST_BYTES = 2 * 1024 * 1024
_VIDEO_STAMPS = {}  # issued by this instance, accessed under _EXECUTION_LOCK
_HOST_SESSION = secrets.token_hex(16)


def _serialized(operation):
    @wraps(operation)
    def guarded(*args, **kwargs):
        wait = kwargs.pop("wait_if_busy_ms", 0)
        if not _EXECUTION_LOCK.acquire(timeout=wait / 1000):
            _EXECUTION_STATE["busyRejected"] += 1
            return {"ok": False, "kind": "busy", "error": "AE bridge is executing another operation",
                    "outcome": "not_started", "retrySafe": True}
        shared = _TRANSPORT_STATE["pipe"]
        if shared and not psc.pipe_acquire():
            _EXECUTION_STATE["busyRejected"] += 1
            _EXECUTION_LOCK.release()
            return {"ok": False, "kind": "busy", "error": "Native pipe is busy",
                    "outcome": "not_started", "retrySafe": True}
        _EXECUTION_STATE["startedAt"] = time.monotonic()
        try:
            return operation(*args, **kwargs)
        finally:
            _EXECUTION_STATE["completed"] += 1
            _EXECUTION_STATE["startedAt"] = None
            if shared:
                psc.pipe_release()
            _EXECUTION_LOCK.release()
    return guarded


# Keep the embedded server and legacy-client JSX guards identical.
from ae_bridge import _wrap_jsx_for_structured_errors


try:
    import PyShiftCore as psc
except Exception:
    psc = None

app = getattr(psc, "app", None)
_BASE_GLOBALS = {}
if psc is not None:
    _BASE_GLOBALS["psc"] = psc
if app is not None:
    _BASE_GLOBALS["app"] = app

_TRANSPORT_STATE = {
    "http": False,
    "pipe": False,
}
_TRANSPORT_ERRORS = {}
if psc is not None and getattr(psc, "pipe_session", lambda: "")():
    _HOST_SESSION = psc.pipe_session()
    _TRANSPORT_STATE["pipe"] = True


def _plugin_artifact_payload():
    path = Path(__file__).resolve().with_name("AE2Claude.aex")
    payload = {"path": str(path), "present": path.is_file()}
    if not path.is_file():
        return payload
    try:
        payload.update(
            {
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "size": path.stat().st_size,
                "modified_ns": path.stat().st_mtime_ns,
            }
        )
    except OSError as exc:
        payload["error"] = str(exc)
    return payload


_PLUGIN_ARTIFACT = _plugin_artifact_payload()


def _health_payload():
    from ae_native_protocol import OPERATIONS
    native = psc.bridgeDiagnostics() if psc is not None and hasattr(psc, "bridgeDiagnostics") else None
    started = _EXECUTION_STATE["startedAt"]
    return {
        "status": "ok",
        "bridge_version": BRIDGE_VERSION,
        "sessionId": _HOST_SESSION,
        "pid": os.getpid(),
        "hostSlot": "dynamic" if _DYNAMIC_PORT else (
            ("beta-2" if _AE_PORT == SECOND_BETA_PORT else "beta-1") if _BETA else "default"),
        "engine": "PyShiftAE",
        "module": "PyShiftCore" if psc is not None else None,
        "module_available": psc is not None,
        "python_version": sys.version.split()[0],
        "plugin_artifact": dict(_PLUGIN_ARTIFACT),
        "port": _AE_PORT,
        "pipe": f"AE2Claude.v1.{os.getpid()}" if _TRANSPORT_STATE["pipe"] else None,
        "transports": {
            "http": _TRANSPORT_STATE["http"],
            "pipe": _TRANSPORT_STATE["pipe"],
        },
        "transport_errors": dict(_TRANSPORT_ERRORS),
        "native": native,
        "execution": {"busy": _EXECUTION_LOCK.locked() or bool(_TRANSPORT_STATE["pipe"] and psc.pipe_busy()), "elapsedMs": round((time.monotonic() - started) * 1000) if started else 0,
                      "completed": _EXECUTION_STATE["completed"], "busyRejected": _EXECUTION_STATE["busyRejected"]},
        "features": {"sessionGuard": True, "wrapsJsxErrors": True, "nativeDeadline": native is not None,
                     "healthWhileBusy": True, "maxRequestBytes": _MAX_REQUEST_BYTES,
                     "nativeAutomation": getattr(psc, "native_snapshot", None) is not None,
                     "nativeOperations": [op for op, fn in OPERATIONS.items() if callable(getattr(psc, fn, None))],
                     "frameDigest": "sha256-size-rgba/1", "browserRequestsRejected": True},
    }


@_serialized
def _execute_native(request, timeout_ms=120000):
    """Allowlisted JSON requests share the same busy gate as Python and JSX."""
    from ae_native_protocol import OPERATIONS, frame_digest, normalize_request
    try:
        if not isinstance(request, dict) or set(request) != {"operation", "arguments"}:
            raise ValueError("native request requires operation and arguments")
        operation = request["operation"]
        arguments = normalize_request(operation, request["arguments"])
        function = getattr(psc, OPERATIONS[operation], None)
        if function is None:
            return {"ok": False, "kind": "native_unavailable", "error": f"Loaded AEX does not support {operation}; install the matching native build",
                    "outcome": "not_started", "retrySafe": True}
    except (ValueError, TypeError, OverflowError) as exc:
        return {"ok": False, "kind": "native_validation", "error": str(exc),
                "outcome": "not_started", "retrySafe": True}
    try:
        if hasattr(psc, "native_set_dispatch_deadline"):
            psc.native_set_dispatch_deadline(timeout_ms)
        if operation in {"property_batch","inspect_streams"}:
            arguments["layer"] = dict(arguments["layer"], comp_id=arguments.pop("comp_id"))
        if operation == "render_changes":
            since = arguments.pop("since")
            previous = _VIDEO_STAMPS.get(since)
            usable = previous is not None and previous[0] == arguments["comp_id"]
            arguments["stamp"] = previous[1] if usable else []
        elif operation == "render_frames":
            known = arguments.pop("known_hashes", None)
        result = function(**arguments)
        if operation == "render_changes":
            token = secrets.token_hex(16)
            _VIDEO_STAMPS[token] = (arguments["comp_id"], result.pop("stamp"))
            if len(_VIDEO_STAMPS) > 512:
                _VIDEO_STAMPS.pop(next(iter(_VIDEO_STAMPS)))
            result.update(token=token, baselineValid=usable, videoOnly=True)
        elif operation in ("pixel_probe", "audio_pcm"):
            import base64
            import zlib
            field = "rgba" if operation == "pixel_probe" else "pcm"
            result[field+"Zlib"] = base64.b64encode(zlib.compress(result.pop(field), 1)).decode("ascii")
        elif operation == "render_frames":
            import base64
            import zlib
            if known is not None and len(known) != len(result["frames"]):
                raise ValueError("incomplete native frames")
            for i, frame in enumerate(result["frames"]):
                raw = frame.pop("rgba")
                if known is not None and frame_digest(frame["width"], frame["height"], raw) == known[i]:
                    # AE may invalidate more frames than an edit actually changed. In this case
                    # omit both compression and pixel transfer, preserving frame order and timing.
                    frame["unchangedSha256"] = known[i]
                else:
                    frame["rgbaZlib"] = base64.b64encode(zlib.compress(raw, 1)).decode("ascii")
        return {"ok": True, "result": result}
    except Exception as exc:
        # A timeout or commit failure is not proof that a write did not happen.
        not_started = "outcome=not_started" in str(exc)
        return {"ok": False, "kind": "native", "error": str(exc),
                "outcome": "not_started" if not_started else "unknown", "retrySafe": not_started}


@_serialized
def _execute_code(source, prefer_exec=False):
    old_stdout = sys.stdout
    capture = io.StringIO()
    sys.stdout = capture
    result = error = None
    try:
        exec_globals = dict(globals())
        exec_globals.update(_BASE_GLOBALS)
        if prefer_exec:
            exec_locals = dict(exec_globals)
            exec_locals["_result"] = None
            compiled = compile(source, "<ae>", "exec")
            exec(compiled, exec_locals, exec_locals)
            result = exec_locals.get("_result")
        else:
            try:
                compiled = compile(source, "<ae>", "eval")
            except SyntaxError:
                exec_locals = dict(exec_globals)
                exec_locals["_result"] = None
                compiled = compile(source, "<ae>", "exec")
                exec(compiled, exec_locals, exec_locals)
                result = exec_locals.get("_result")
            else:
                # Runtime SyntaxError must not replay an expression with side effects.
                result = eval(compiled, exec_globals, exec_globals)
        # Formatting can run user code too; report failures after execution honestly.
        if result is not None:
            result = repr(result)
    except Exception:
        error = traceback.format_exc()
    finally:
        output = capture.getvalue()
        sys.stdout = old_stdout

    response = {"ok": error is None}
    if result is not None and error is None:
        response["result"] = result
    if output:
        response["output"] = output
    if error:
        response["error"] = error
    return response


@_serialized
def _execute_jsx(script, timeout_ms=120000):
    """Execute ExtendScript via AEGP_ExecuteScript and return result."""
    try:
        if not app or not hasattr(app, "executeScript"):
            return {"ok": False, "error": "executeScript not available"}
        if not 1 <= timeout_ms <= 600000:
            return {"ok": False, "kind": "validation", "error": "timeout_ms must be 1-600000", "outcome": "not_started", "retrySafe": True}
        if psc is not None and hasattr(psc, "bridgeDiagnostics"):
            result = app.executeScript(_wrap_jsx_for_structured_errors(script), timeout_ms)
        else:
            result = app.executeScript(_wrap_jsx_for_structured_errors(script))
        if isinstance(result, str) and result.startswith("{"):
            try:
                err_obj = json.loads(result)
            except json.JSONDecodeError:
                err_obj = None
            if isinstance(err_obj, dict) and _JSX_ERROR_KEY in err_obj:
                response = {
                    "ok": False,
                    "kind": "jsx",
                    "error": err_obj.get(_JSX_ERROR_KEY, "Unknown JSX error"),
                }
                for key in ("name", "line", "fileName", "stack"):
                    if err_obj.get(key) is not None:
                        response[key] = err_obj[key]
                return response
            if isinstance(err_obj, dict) and "__jsx_error__" in err_obj:
                response = {"ok": False, "kind": "jsx-native",
                            "error": err_obj.get("__jsx_error__", result)}
                if err_obj.get("outcome") == "not_started" and err_obj.get("retrySafe") is True:
                    response.update(outcome="not_started", retrySafe=True)
                return response
        return {"ok": True, "result": result}
    except Exception as exc:
        not_started = str(exc).startswith(("AE task deadline expired before execution;", "AE task cancelled before execution;", "AE task queue overloaded;", "AE dispatcher is shutting down;"))
        return {"ok": False, "error": str(exc), "kind": "native",
                "outcome": "not_started" if not_started else "unknown", "retrySafe": not_started}


class _AEHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def setup(self):
        super().setup()
        self.connection.settimeout(5)
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def _respond(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        if status >= 400:
            self.close_connection = True
        try:
            self.send_response(status)
            if self.close_connection:
                self.send_header("Connection", "close")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError, OSError):
            pass  # Client deadline does not cancel or replay the AE operation.

    def _trusted_local_request(self):
        # This is a native-client execution API, never a browser API. Binding to
        # loopback alone does not stop cross-origin text/plain POSTs or DNS rebinding.
        hosts = self.headers.get_all('Host', [])
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        if (len(hosts) != 1 or hosts[0].lower() not in allowed
                or self.headers.get('Origin') is not None
                or self.headers.get('Sec-Fetch-Site') is not None):
            self._respond({'ok': False, 'error': 'untrusted_request_origin',
                           'outcome': 'not_started', 'retrySafe': False}, 403)
            return False
        return True

    def _session_matches(self):
        supplied = self.headers.get_all("X-AE-Session", [])
        # Older primary clients remain usable. Secondary clients must pin a session.
        if supplied == [_HOST_SESSION] or (not supplied and not _DYNAMIC_PORT and self.server.server_port != SECOND_BETA_PORT):
            return True
        self.close_connection = True
        self._respond({"ok": False, "kind": "instance_changed", "error": "AE session changed or missing",
                       "outcome": "not_started", "retrySafe": False})
        return False

    def handle_one_request(self):
        if getattr(self.server,"stopping",False):
            self.close_connection=True
            return
        super().handle_one_request()

    def do_POST(self):
        if not self._trusted_local_request() or not self._session_matches():
            return
        path = self.path.rstrip("/")
        if path not in {"", "/exec", "/jsx", "/native"}:
            self._respond({"ok": False, "error": "unknown_endpoint", "outcome": "not_started"}, 404)
            return
        try:
            if self.headers.get('Transfer-Encoding') is not None or len(self.headers.get_all('Content-Length', [])) != 1:
                raise ValueError('ambiguous_body_framing')
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= _MAX_REQUEST_BYTES:
                self._respond({"ok": False, "error": "invalid_body_size", "outcome": "not_started"}, 413)
                return
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError("incomplete_body")
            body = raw.decode("utf-8")
            timeout_ms = int(self.headers.get("X-AE-Timeout-Ms", "120000"))
            wait = int(self.headers.get("X-AE-Wait-If-Busy-Ms", "0"))
            if not 1 <= timeout_ms <= 600000 or not 0 <= wait <= min(1000, timeout_ms):
                raise ValueError("invalid timeout or busy wait")
            if path == "/native":
                response = _execute_native(json.loads(body), timeout_ms=timeout_ms, wait_if_busy_ms=wait)
            else:
                response = _execute_jsx(body, timeout_ms, wait_if_busy_ms=wait) if path == "/jsx" else _execute_code(body, wait_if_busy_ms=wait)
            self._respond(response)
        except (ValueError, UnicodeError, OSError) as exc:
            self._respond({"ok": False, "error": str(exc), "outcome": "not_started"}, 400)

    def do_GET(self):
        if not self._trusted_local_request():
            return
        if self.path.startswith("/events?after=") and callable(getattr(psc,"host_events",None)):
            if not self._session_matches():
                return
            try:
                after=int(self.path.split("=",1)[1])
                if not 0<=after<2**63:raise ValueError("invalid event cursor")
                self._respond({"ok":True,"events":psc.host_events(after)})
            except ValueError as exc:self._respond({"ok":False,"error":str(exc)},400)
            return
        if self.path.rstrip("/") not in {"", "/health"}:
            self._respond({"ok": False, "error": "unknown_endpoint"}, 404)
            return
        self._respond(_health_payload())

    def log_message(self, *args):
        pass


class _AEHTTPServer(HTTPServer):
    """Bounded transport concurrency; AE/Python execution is still serialized."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    request_queue_size = 64
    daemon_threads = False
    block_on_close = True

    def __init__(self, *args, **kwargs):
        self._slots = threading.BoundedSemaphore(16)
        self._workers = ThreadPoolExecutor(max_workers=16,thread_name_prefix="AE-http")
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            self._workers.submit(self.process_request_thread,request,client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            self.finish_request(request,client_address)
        except Exception:
            self.handle_error(request,client_address)
        finally:
            self.shutdown_request(request)
            self._slots.release()

    def server_close(self):
        self.stopping=True
        super().server_close()
        self._workers.shutdown(wait=True)


def _bind_editor(primary, secondary=None):
    # Bind directly. A probe followed by bind can race simultaneous startups.
    try:
        return _AEHTTPServer(("127.0.0.1", primary), _AEHandler)
    except OSError as exc:
        if secondary is None or not (exc.errno == errno.EADDRINUSE
                                     or getattr(exc, "winerror", None) in (10048, 10013)):
            raise
    return _AEHTTPServer(("127.0.0.1", secondary), _AEHandler)


# Importing this module in tests/CLI must never occupy the live AE ports.
_window_task = None
if psc is not None:
    try:
        second = _BETA and Path(sys.executable).name.casefold() == "afterfx (beta).exe"
        try:
            _srv = _bind_editor(_AE_PORT, SECOND_BETA_PORT if second else None)
        except OSError as err:
            if not _TRANSPORT_STATE["pipe"] or (err.errno != errno.EADDRINUSE and getattr(err, "winerror", None) not in (10048,10013)):
                raise
            _srv = _bind_editor(0)
            _DYNAMIC_PORT = True
        _AE_PORT = _srv.server_port
        if _TRANSPORT_STATE["pipe"]:
            psc.pipe_http_port(_AE_PORT)
    except Exception:
        _TRANSPORT_ERRORS["http"] = traceback.format_exc()
    else:
        _TRANSPORT_STATE["http"] = True
        _http_thread = threading.Thread(target=_srv.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        _http_thread.start()
        _window_task = ae_window_placement.start(__file__)


def shutdown_bridge():
    ae_window_placement.finish(_window_task)
    if _TRANSPORT_STATE["http"]:
        _srv.stopping=True
        _srv.shutdown()
        _srv.server_close()
        _http_thread.join()
        _TRANSPORT_STATE["http"] = False
