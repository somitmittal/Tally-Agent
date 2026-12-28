#!/usr/bin/env python3
"""Per-workspace state isolation.

The workspace is the isolation unit: every authenticated user belongs to a
workspace (several users may share one), the demo is its own workspace, and
all mutable state files live under ``<base>/<workspace_id>/``.  A request
binds its workspace in a context variable; state modules resolve their
legacy default path (repo-root ``.*_state.json`` etc.) into the bound
workspace directory, so concurrent requests for different workspaces can
never read or flip each other's files.  With no workspace bound (CLI,
unit tests) paths behave exactly as before.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager
import time
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import fcntl  # POSIX file locking
except Exception:  # pragma: no cover - Windows
    fcntl = None
try:
    import msvcrt  # Windows file locking
except Exception:  # pragma: no cover - POSIX
    msvcrt = None


def _lock_fh(fh):
    if fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    elif msvcrt is not None:  # pragma: no cover - Windows
        fh.seek(0)
        if not fh.read(1):
            fh.write(" "); fh.flush()
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)


def _unlock_fh(fh):
    if fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    elif msvcrt is not None:  # pragma: no cover - Windows
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

ROOT = Path(__file__).resolve().parent

STATE_FILENAMES = (
    ".phase2_state.json", ".phase3_state.json", ".phase4_state.json",
    ".phase5_state.json", ".phase6_state.json", ".ai_native_state.json",
    ".stuck_money_state.json", ".intake_gate_state.json",
    ".completed_vouchers.json", ".ledger_rules.json",
)

DEMO_WORKSPACE_ID = "demo"

_current_dir: contextvars.ContextVar = contextvars.ContextVar(
    "tb_workspace_dir", default=None)
_current_id: contextvars.ContextVar = contextvars.ContextVar(
    "tb_workspace_id", default=None)
_mock_enabled: contextvars.ContextVar = contextvars.ContextVar(
    "tb_mock_enabled", default=False)

_LOCKS: Dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()
_HELD = threading.local()


def _held() -> set:
    if not hasattr(_HELD, "paths"):
        _HELD.paths = set()
    return _HELD.paths


def _lock_for(path: Path) -> threading.RLock:
    key = str(path)
    with _LOCKS_GUARD:
        if key not in _LOCKS:
            _LOCKS[key] = threading.RLock()
        return _LOCKS[key]


def sanitise_workspace_id(raw: Any) -> str:
    """Safe directory name for a workspace id; never allows traversal."""
    s = str(raw or "").strip().lower()
    if (re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", s)
            and s not in {"con", "prn", "aux", "nul"}
            and not re.fullmatch(r"(com|lpt)[1-9]", s)):
        return s
    digest = hashlib.sha256(s.encode("utf-8", "ignore")).hexdigest()[:24]
    return f"ws_{digest}"


def workspace_dir(base: Path, workspace_id: Any) -> Path:
    base = Path(base)
    target = (base / sanitise_workspace_id(workspace_id)).resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError("Invalid workspace")
    target.mkdir(parents=True, exist_ok=True)
    return target


def bind_workspace(directory: Optional[Path], workspace_id: Optional[str] = None,
                   mock_enabled: bool = False):
    """Bind workspace for this request/context; returns reset tokens."""
    return (
        _current_dir.set(Path(directory) if directory else None),
        _current_id.set(workspace_id),
        _mock_enabled.set(bool(mock_enabled)),
    )


def reset_workspace(tokens) -> None:
    for var, tok in zip((_current_dir, _current_id, _mock_enabled), tokens):
        try:
            var.reset(tok)
        except Exception:
            pass


def current_workspace_dir() -> Optional[Path]:
    return _current_dir.get()


def current_workspace_id() -> Optional[str]:
    return _current_id.get()


def mock_enabled() -> bool:
    return bool(_mock_enabled.get())


def set_mock_enabled(value: bool) -> None:
    _mock_enabled.set(bool(value))


def resolve_state_path(path: Any) -> Path:
    """Redirect a legacy repo-root state default into the bound workspace.

    Explicit non-default paths (tests, CLI --state) are honoured unchanged.
    """
    p = Path(path)
    ws = _current_dir.get()
    if ws is None:
        return p
    # Any known state filename is workspace-owned while bound, including
    # env-var overrides pointing at a shared legacy location.
    if p.name in STATE_FILENAMES:
        return ws / p.name
    # Custom-named env state paths must not be shared across workspaces:
    # while a workspace is bound, any state path outside it is redirected
    # to the same basename inside the workspace.
    # Any path outside the bound workspace redirects into it, whatever
    # its name (custom env state paths included) — except the small
    # allowlist of global/workspace-scoped files callers manage directly.
    if p.name in {"registry.json", "settings.json", "history.json",
                  ".history_migrated", ".legacy_migrated.json"}:
        return p
    try:
        if not p.resolve().is_relative_to(ws.resolve()):
            return ws / p.name
    except Exception:
        return ws / p.name
    return p


def atomic_write_text(path: Any, text: str) -> None:
    """Locked, atomic write: temp file in same dir + fsync + os.replace."""
    p = resolve_state_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(p):
        lock_path = p.with_name(p.name + ".lock")
        lock_fh = None
        try:
            if (fcntl is not None or msvcrt is not None) and str(p) not in _held():
                lock_fh = os.fdopen(os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600), "a+")
                _lock_fh(lock_fh)
                _held().add(str(p))
            tmp = p.with_name(f".{p.name}.tmp-{os.getpid()}-{threading.get_ident()}")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, p)
        finally:
            if lock_fh is not None:
                _held().discard(str(p))
                try:
                    _unlock_fh(lock_fh)
                    lock_fh.close()
                except Exception:
                    pass


def read_state_text(path: Any) -> Optional[str]:
    p = resolve_state_path(path)
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return None


def migrate_legacy_state(base: Path, ws_dir: Path, legacy_root: Path = ROOT) -> bool:
    """Copy pre-isolation single-user state into the first real workspace.

    Runs at most once globally (marker in base); legacy files are copied,
    never moved/deleted, so nothing is lost if migration is interrupted.
    Returns True when this call performed the migration.
    """
    base = Path(base); ws_dir = Path(ws_dir)
    base.mkdir(parents=True, exist_ok=True)
    marker = base / ".legacy_migrated.json"
    with file_lock(marker):
        if marker.is_file():
            return False
        copied = []
        for name in STATE_FILENAMES:
            src = Path(legacy_root) / name
            dst = ws_dir / name
            if src.is_file() and not dst.is_file():
                try:
                    data = src.read_bytes()
                    tmp = dst.with_name(f".{name}.mig-{os.getpid()}")
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    os.fchmod(fd, 0o600)
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(data)
                    os.replace(tmp, dst)
                    copied.append(name)
                except Exception:
                    pass
        atomic_write_text(marker, json.dumps(
            {"workspace": ws_dir.name, "copied": copied,
             "at": int(time.time())}, indent=2))
        return True


@contextmanager
def file_lock(path):
    """Cross-process lock (POSIX flock) + in-process lock for a file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(p):
        fh = None
        try:
            if (fcntl is not None or msvcrt is not None) and str(p) not in _held():
                fh = os.fdopen(os.open(p.with_name(p.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600), "a+")
                _lock_fh(fh)
                _held().add(str(p))
            yield
        finally:
            if fh is not None:
                _held().discard(str(p))
                try:
                    _unlock_fh(fh); fh.close()
                except Exception:
                    pass
