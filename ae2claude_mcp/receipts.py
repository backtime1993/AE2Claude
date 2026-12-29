"""Cross-process write receipts. A lost response never grants permission to run again."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path

from ae_bridge import configured_bridge_port


def _key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,128}", key, re.ASCII):
        raise ValueError("request_id requires 1..128 ASCII letters, digits, dots, hyphens or underscores")
    return key


@contextmanager
def _db():
    import sqlite3
    base = Path(os.environ.get("AE2CLAUDE_RECEIPT_DIR") or
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AE2Claude" / "receipts")
    base.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(base / "writes.sqlite3", timeout=8)
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS requests (
          id TEXT PRIMARY KEY, kind TEXT NOT NULL, digest TEXT NOT NULL, created REAL,
          stage TEXT NOT NULL, detail TEXT, result TEXT)""")
        with db:
            yield db
    finally:
        db.close()


def _encode(data):
    return json.dumps(data, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def stage(key, name, **detail):
    with _db() as db:
        db.execute("UPDATE requests SET stage=?,detail=? WHERE id=? AND result IS NULL",
                   (name, _encode(detail), _key(key)))


def lookup(key):
    with _db() as db:
        row = db.execute("SELECT kind,created,stage,detail,result FROM requests WHERE id=?", (_key(key),)).fetchone()
    if not row:
        return {"ok":False,"requestId":key,"status":"not_found","retrySafe":False}
    kind, created, progress, detail, text = row
    return {"ok":True,"requestId":key,"operation":kind,"created":created,"stage":progress,
            "status":"recorded" if text else "in_progress_or_unknown", "retrySafe":False,
            "detail":json.loads(detail) if detail else {}, "result":json.loads(text) if text else None}


def once(key, kind, payload, invoke):
    if key is None:
        return invoke()
    key = _key(key)
    identity = [kind, configured_bridge_port(), os.environ.get("AE2CLAUDE_PID"), payload]
    digest = hashlib.sha256(_encode(identity).encode("ascii")).hexdigest()
    # The unique constraint arbitrates between clients. Commit before any host I/O.
    with _db() as db:
        claimed = db.execute("INSERT OR IGNORE INTO requests(id,kind,digest,created,stage) VALUES(?,?,?,?,?)",
                             (key, kind, digest, time.time(), "claimed")).rowcount
        if not claimed:
            previous, text = db.execute("SELECT digest,result FROM requests WHERE id=?", (key,)).fetchone()
            if previous != digest:
                raise ValueError("request_id already belongs to a different operation or target")
            if text is None:
                return {"ok":False,"requestId":key,"outcome":"unknown","retrySafe":False,
                        "error":"in_progress_or_unknown","hint":"Check ae_receipt and AE state. Do not repeat."}
            return {**json.loads(text), "fromReceipt":True}
    try:
        result = dict(invoke(), requestId=key)
        try:
            text = _encode(result)
            if len(text) > 1024**2:
                raise ValueError("large result")
        except (ValueError, TypeError):
            text = _encode({"ok":False,"requestId":key,"resultOmitted":True,
                            "originalOK":bool(result.get("ok")),"outcome":result.get("outcome","unknown"),
                            "retrySafe":False})
    except Exception as exc:
        failure = {"ok":False,"requestId":key,"outcome":getattr(exc,"payload",{}).get("outcome","unknown"),
                   "error":type(exc).__name__,"retrySafe":False}
        _finish(key, _encode(failure))
        raise
    _finish(key, text)
    return result


def _finish(key, text):
    with _db() as db:
        db.execute("UPDATE requests SET result=? WHERE id=? AND result IS NULL", (text,key))
