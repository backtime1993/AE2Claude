"""Local AEP1 peer. One bounded operation per pipe connection, never replay on disconnect."""
from __future__ import annotations

import ctypes
import json
import os
import re
import struct
import time

PREFIX = "AE2Claude.v1."
MAGIC = 0x31504541
HEADER = struct.Struct("<4I32s")
REPLY = struct.Struct("<3I")
MAX_DATA = 32 << 20


def _process(pid):
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    h = kernel.OpenProcess(0x1000, False, pid)
    if not h:
        raise OSError("Cannot inspect the pipe host")
    try:
        path = ctypes.create_unicode_buffer(32768)
        n = w.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(n)):
            raise OSError("AE executable unavailable")
        return path.value
    finally:
        kernel.CloseHandle(h)


def _verify(handle, pid):
    from ctypes import wintypes as w
    actual = w.DWORD()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetNamedPipeServerProcessId.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    if not kernel.GetNamedPipeServerProcessId(handle, ctypes.byref(actual)) or actual.value != pid:
        raise ConnectionError("Unexpected pipe owner")
    if os.path.basename(_process(pid)).casefold() not in {"afterfx.exe", "afterfx (beta).exe"}:
        raise ConnectionError("Not an After Effects process")


def _io(handle, value, end, *, write=False):
    import _winapi as api
    amount = len(value) if write else value
    data = bytearray()
    while amount:
        ms = int((end - time.monotonic()) * 1000)
        if ms < 1:
            raise TimeoutError("AE pipe deadline exceeded")
        if write:
            ov, _ = api.WriteFile(handle, value, True)
        else:
            ov, _ = api.ReadFile(handle, amount, True)
        if api.WaitForSingleObject(ov.event, ms) != 0:
            ov.cancel()
            try:
                ov.GetOverlappedResult(True)
            except OSError:
                pass
            raise TimeoutError("AE pipe deadline exceeded")
        n, error = ov.GetOverlappedResult(True)
        if error or not 0 < n <= amount:
            raise ConnectionError("Incomplete AE pipe message")
        if write:
            value = value[n:]
        elif n == amount and not data:
            return ov.getbuffer()
        else:
            data.extend(ov.getbuffer())
        amount -= n
    return bytes(data)


def exchange(pid, session, op, body=b"", timeout_ms=5000):
    import _winapi as api
    if (type(pid) is not int or not 0 < pid < 2**32 or op not in range(5)
            or (op and not re.fullmatch("[a-f0-9]{32}", session))
            or not 1 <= timeout_ms <= 600000 or len(body) > 2 << 20):
        raise ValueError("invalid pipe request")
    path = "\\\\.\\pipe\\" + PREFIX + str(pid)
    packet = HEADER.pack(MAGIC, op, timeout_ms, len(body), session.encode("ascii")) + body
    end = time.monotonic() + timeout_ms / 1000
    # OVERLAPPED + SQOS anonymous. The server never needs to impersonate a client.
    handle = api.CreateFile(path, 0xc0000000, 0, 0, 3, 0x40100000, 0)
    try:
        _verify(handle, pid)
        _io(handle, packet, end, write=True)
        magic, size, total = REPLY.unpack(_io(handle, REPLY.size, end))
        if magic != MAGIC or not 0 < size <= MAX_DATA or total > MAX_DATA or (total and op not in (2,4)):
            raise ValueError("invalid AE pipe response header")
        row = json.loads(_io(handle, size, end).decode("utf-8"))
        if not isinstance(row, dict) or type(row.get("ok")) is not bool:
            raise ValueError("invalid AE pipe response")
        if op == 2 and row["ok"]:
            frames = row["frames"]
            if not isinstance(frames, list) or not 1 <= len(frames) <= 16:
                raise ValueError("invalid frame count")
            for f in frames:
                w, h = f["width"], f["height"]
                if type(w) is not int or type(h) is not int or min(w, h) <= 0 or w*h*4 > total:
                    raise ValueError("invalid frame layout")
                f["rgba"] = _io(handle, w*h*4, end)
                total -= w*h*4
        if op == 4 and row["ok"]:
            w,h,depth = row["width"],row["height"],row["depth"]
            if (type(w) is not int or type(h) is not int or min(w,h)<1 or depth not in (8,16,32)
                    or w*h*4*(depth//8) != total):
                raise ValueError("invalid pixel probe layout")
            row["rgba"] = _io(handle, total, end)
            total = 0
        if total:
            raise ValueError("unexpected binary payload")
        try:
            _io(handle, b"\x01", end, write=True)
        except OSError:
            pass  # A complete response already arrived.
        return row
    finally:
        api.CloseHandle(handle)


def hello(pid, expected=None):
    data = exchange(pid, "", 0, timeout_ms=1200)
    session = data.get("sessionId")
    if (not data["ok"] or data.get("protocol") != 1 or data.get("pid") != pid
            or not isinstance(session, str) or not re.fullmatch("[a-f0-9]{32}", session)
            or type(data.get("port")) is not int or not 0 <= data["port"] <= 65535
            or (expected is not None and session != expected)):
        raise ConnectionError("AE pipe instance changed")
    return data


def discover():
    if os.name != "nt":
        return []
    try:
        names = os.listdir("\\\\.\\pipe\\")
    except OSError:
        return []
    result = []
    for name in names:
        if re.fullmatch(re.escape(PREFIX) + r"[1-9]\d{0,9}", name):
            try:
                result.append(hello(int(name[len(PREFIX):])))
            except (OSError, ValueError, OverflowError):
                continue
    return sorted(result, key=lambda item: item["pid"])


def pixels(pid, session, args, timeout_ms):
    packet = struct.pack("<10id", args["comp_id"],args["layer_id"],args["effect_index"],
                         ("output","before","after").index(args["stage"]), args["depth"],args["downsample"],
                         *(args["roi"] or [0]*4), args["time"])
    result = exchange(pid, session, 4, packet, timeout_ms)
    if result["ok"] and result["depth"] != args["depth"]:
        raise ValueError("unexpected pixel depth")
    return result


def frames(pid, session, args, timeout_ms):
    times = args["times"]
    packet = struct.pack("<9i" + "d"*len(times), args["comp_id"], args["layer_id"], args["downsample"],
                         int(args["display"]), len(times), *(args["roi"] or [0]*4), *times)
    result = exchange(pid, session, 2, packet, timeout_ms)
    if result["ok"]:
        if len(result["frames"]) != (len(times) or 1) or (args["comp_id"] and result["compId"] != args["comp_id"]):
            raise ValueError("wrong frame batch")
        for f, t in zip(result["frames"], times):
            if not abs(f["time"] - t) <= 1e-6:
                raise ValueError("wrong frame time")
    return result
