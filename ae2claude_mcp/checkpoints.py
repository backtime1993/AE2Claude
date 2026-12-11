"""Filesystem-backed After Effects project checkpoints.

Copy the saved AEP. Persist outstanding edits only on explicit request.
Reverting first creates a recovery checkpoint, then atomically restores the
selected AEP over the original project path and reopens it in After Effects.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import secrets
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ae_bridge import AEBridge


def _canonical_path(source_path: str) -> str:
    drive, _ = ntpath.splitdrive(source_path)
    if drive:
        return ntpath.normcase(ntpath.normpath(source_path))
    return os.path.normcase(os.path.abspath(os.path.normpath(source_path)))


def project_key(source_path: str) -> str:
    drive, _ = ntpath.splitdrive(source_path)
    stem = (
        ntpath.splitext(ntpath.basename(source_path))[0]
        if drive
        else Path(source_path).stem
    )
    safe = "".join(c if c.isalnum() or c in "._- " else "_" for c in stem)
    digest = hashlib.sha256(_canonical_path(source_path).encode("utf-8")).hexdigest()
    return f"{(safe.strip() or 'project')[:48]}_{digest[:12]}"


class CheckpointStore:
    def __init__(self, root: Path | None = None, keep: int | None = None) -> None:
        configured = os.environ.get("AE2CLAUDE_CHECKPOINT_DIR")
        self.root = Path(root or configured or (Path(tempfile.gettempdir()) / "ae2claude_checkpoints"))
        self.root.mkdir(parents=True, exist_ok=True)
        configured_keep = os.environ.get("AE2CLAUDE_CHECKPOINT_KEEP")
        self.keep = max(1, keep or int(configured_keep or "30"))

    def make_id(self) -> str:
        return f"{int(time.time() * 1000)}_{secrets.token_hex(4)}"

    def project_dir(self, source_path: str) -> Path:
        path = self.root / project_key(source_path)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def aep_path(self, source_path: str, checkpoint_id: str) -> Path:
        return self.project_dir(source_path) / f"{checkpoint_id}.aep"

    def meta_path(self, source_path: str, checkpoint_id: str) -> Path:
        return self.project_dir(source_path) / f"{checkpoint_id}.json"

    def write_meta(self, source_path: str, checkpoint_id: str, data: dict[str, Any]) -> dict[str, Any]:
        meta = {
            "id": checkpoint_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "sourceProjectPath": source_path,
            **data,
        }
        target = self.meta_path(source_path, checkpoint_id)
        staged = target.with_suffix(".json.tmp")
        staged.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(staged, target)
        return meta

    def _entries(self, source_path: str) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for meta_path in self.project_dir(source_path).glob("*.json"):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(meta, dict) or meta.get("id") != meta_path.stem:
                continue
            original = meta.get("sourceProjectPath")
            if not isinstance(original, str) or not isinstance(meta.get("timestamp"), str):
                continue
            try:
                aep = self.lookup(source_path, meta["id"])
            except (ValueError, OSError):
                continue
            if aep.is_file() and _canonical_path(original) == _canonical_path(source_path):
                entries.append(meta)
        entries.sort(key=lambda item: item["timestamp"], reverse=True)
        return entries

    def list(self, source_path: str, limit: int = 20) -> list[dict[str, Any]]:
        return self._entries(source_path)[: max(1, min(limit, 200))]

    def lookup(self, source_path: str, checkpoint_id: str) -> Path:
        if not checkpoint_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in checkpoint_id):
            raise ValueError("Invalid checkpoint id")
        path = self.aep_path(source_path, checkpoint_id)
        if path.resolve().parent != self.project_dir(source_path).resolve():
            raise ValueError("Checkpoint escaped project directory")
        if not path.is_file():
            raise FileNotFoundError(f"Checkpoint not found: {checkpoint_id}")
        return path

    def prune(self, source_path: str) -> list[str]:
        entries = self._entries(source_path)
        removed: list[str] = []
        for meta in entries[self.keep :]:
            checkpoint_id = str(meta["id"])
            self.aep_path(source_path, checkpoint_id).unlink(missing_ok=True)
            self.meta_path(source_path, checkpoint_id).unlink(missing_ok=True)
            removed.append(checkpoint_id)
        return removed


def _saved_project_path(ae: AEBridge) -> str | None:
    return _source(ae.project_info())


def _source(info: dict) -> str | None:
    value = info.get("file")
    if not value or value == "unsaved":
        return None
    return str(value)


def create_checkpoint(
    ae: AEBridge,
    label: str = "MCP checkpoint",
    *,
    save_current_aep: bool = False,
    expected: dict | None = None,
    store: CheckpointStore | None = None,
) -> dict[str, Any]:
    store = store or CheckpointStore()
    info = ae.project_info()
    source_path = _source(info)
    if expected is not None and (expected["project"] != source_path or expected["revision"] != info.get("revision")):
        raise RuntimeError("project_changed")
    if source_path is None:
        return {"ok": True, "skipped": True, "reason": "unsaved_project"}

    checkpoint_id = store.make_id()
    destination = store.aep_path(source_path, checkpoint_id)
    destination_json = json.dumps(str(destination), ensure_ascii=False)
    code = f"""
(function () {{
    if (app.project.file === null) {{
        return JSON.stringify({{ok:true,skipped:true,reason:"unsaved_project"}});
    }}
    if(app.project.file.fsName!==new File({json.dumps(source_path)}).fsName)return JSON.stringify({{ok:false,error:"project_changed"}});
    var revision={json.dumps(info.get("revision"))};
    if(revision!==null && app.project.revision!==revision)
        return JSON.stringify({{ok:false,error:"revision_changed"}});
    var dirty=app.project.dirty;
    try {{ if(dirty && {json.dumps(save_current_aep)})app.project.save(); }}
    catch (err) {{ return JSON.stringify({{ok:false,error:"save_failed: " + String(err)}}); }}
    if(!app.project.file || app.project.file.fsName!==new File({json.dumps(source_path)}).fsName ||
       ({json.dumps(save_current_aep)} && app.project.dirty))
        return JSON.stringify({{ok:false,error:"save_not_verified"}});
    var source = app.project.file;
    var destination = new File({destination_json});
    if (!source.copy(destination.fsName)) {{
        return JSON.stringify({{ok:false,error:"checkpoint_copy_failed"}});
    }}
    var comp = app.project.activeItem;
    return JSON.stringify({{
        ok:true,revision:app.project.revision,sourceProjectPath:source.fsName,savedTo:destination.fsName,
        sizeBytes:destination.length,includesUnsavedEdits:!dirty||{json.dumps(save_current_aep)},
        activeCompId:(comp && comp instanceof CompItem) ? String(comp.id) : null,
        currentTime:(comp && comp instanceof CompItem) ? comp.time : 0
    }});
}})();
"""
    raw = ae.run_jsx(code, timeout=120_000)
    result = json.loads(raw)
    if not result.get("ok"):
        raise RuntimeError(result.get("error", "checkpoint_failed"))
    if result.get("skipped"):
        return result
    if result.get("sourceProjectPath") != source_path:
        raise RuntimeError("checkpoint_project_changed")
    if not destination.exists() or destination.stat().st_size == 0:
        raise RuntimeError("AE reported success but checkpoint file is missing")
    meta = store.write_meta(
        source_path,
        checkpoint_id,
        {
            "label": label[:200],
            "revision": result.get("revision"),
            "sha256": _digest(destination),
            "includesUnsavedEdits":result.get("includesUnsavedEdits", True),
            "activeCompId": result.get("activeCompId"),
            "currentTime": result.get("currentTime", 0),
            "sizeBytes": destination.stat().st_size,
        },
    )
    meta["path"] = str(destination)
    meta["pruned"] = store.prune(source_path)
    return {"ok": True, **meta}


def list_checkpoints(
    ae: AEBridge,
    *,
    limit: int = 20,
    store: CheckpointStore | None = None,
) -> dict[str, Any]:
    source_path = _saved_project_path(ae)
    if source_path is None:
        return {"ok": True, "project": None, "checkpoints": []}
    store = store or CheckpointStore()
    return {
        "ok": True,
        "project": source_path,
        "checkpoints": store.list(source_path, limit=limit),
    }


def _digest(path: Path) -> str:
    with path.open("rb") as raw:
        return hashlib.file_digest(raw, "sha256").hexdigest()


def protected_checkpoint(ae: AEBridge, label: str, **options: Any) -> dict:
    result = create_checkpoint(ae, label, **options)
    if result.get("skipped") or result.get("includesUnsavedEdits") is not True:
        raise RuntimeError("checkpoint_incomplete: save the project or explicitly include pending edits")
    return result


def revert_checkpoint(
    ae: AEBridge,
    checkpoint_id: str,
    *,
    store: CheckpointStore | None = None,
) -> dict[str, Any]:
    store = store or CheckpointStore()
    initial = ae.project_info()
    source_path = _source(initial)
    if source_path is None:
        raise RuntimeError("Cannot revert an unsaved project")
    checkpoint = store.lookup(source_path, checkpoint_id)
    meta_file=store.meta_path(source_path, checkpoint_id)
    saved_view=json.loads(meta_file.read_text("utf8")) if meta_file.is_file() else {}

    if (saved_view.get("id") != checkpoint_id or
            _canonical_path(saved_view.get("sourceProjectPath", "")) != _canonical_path(source_path)):
        raise RuntimeError("checkpoint_metadata_mismatch")
    source = Path(source_path)
    staged = source.parent / f".{source.name}.ae2claude-{store.make_id()}.tmp"
    try:
        # Retention pruning during recovery creation may remove the requested
        # snapshot. Preserve it before saving or closing the current project.
        shutil.copy2(checkpoint, staged)
        if not staged.stat().st_size or (saved_view.get("sha256") and _digest(staged) != saved_view["sha256"]):
            raise RuntimeError("checkpoint_corrupt")
        expected = {"project": source_path, "revision": initial.get("revision")}
        recovery = protected_checkpoint(ae, f"Before revert to {checkpoint_id}", store=store,
                                        save_current_aep=True, expected=expected)
        if recovery["sourceProjectPath"] != source_path or _digest(source) != recovery["sha256"]:
            raise RuntimeError("recovery_source_changed")
        # Test and close in one main-thread dispatch. Never discard a later edit.
        close_code = f"""
(function(){{
    var project=app.project, revision={json.dumps(recovery["revision"])};
    if (!project.file || project.file.fsName!==new File({json.dumps(source_path)}).fsName ||
        project.dirty!==false || project.revision!==revision)
        return JSON.stringify({{ok:false,error:"project_changed_before_close"}});
    if (!app.project.close(CloseOptions.DO_NOT_SAVE_CHANGES))
        return JSON.stringify({{ok:false,error:"project_close_failed"}});
    return JSON.stringify({{ok:true}});
}})()
"""
        close_result = json.loads(ae.run_jsx(close_code, timeout=60_000))
        if not close_result.get("ok"):
            raise RuntimeError(close_result.get("error", "project_close_failed"))
        try:
            if _digest(source) != recovery["sha256"]:
                raise RuntimeError("source_changed_after_close")
            os.replace(staged, source)
        except Exception:
            ae.run_jsx(f'if(!app.project.file && !app.project.numItems && !app.project.dirty) '
                       f'app.open(new File({json.dumps(str(source))}));', timeout=120_000)
            raise
    finally:
        staged.unlink(missing_ok=True)

    open_code = f"""
(function () {{
    try {{
        if(app.project.file || app.project.numItems || app.project.dirty)
            return JSON.stringify({{ok:false,error:"project_changed_before_reopen"}});
        app.open(new File({json.dumps(str(source))}));
        var id={json.dumps(saved_view.get("activeCompId"))},t={json.dumps(saved_view.get("currentTime",0))};
        if(id){{var c=app.project.itemByID(Number(id));if(c instanceof CompItem){{c.openInViewer();c.time=Math.min(c.duration,Math.max(0,t));}}}}
        return JSON.stringify({{ok:true,path:app.project.file.fsName}});
    }} catch (err) {{
        return JSON.stringify({{ok:false,error:String(err)}});
    }}
}})();
"""
    opened = json.loads(ae.run_jsx(open_code, timeout=120_000))
    if not opened.get("ok") or opened.get("path") != source_path:
        raise RuntimeError(opened.get("error", "project_reopen_failed"))
    return {
        "ok": True,
        "restoredCheckpoint": checkpoint_id,
        "project": source_path,
        "recoveryCheckpoint": recovery.get("id"),
    }
