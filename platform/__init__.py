"""Bridge AI platform control plane.

WARNING — stdlib shadowing: this package is named ``platform``, like the
Python standard-library module. When the repo root is on ``sys.path``
(as it is for ``web/server.py``), ``import platform`` resolves here.
To keep that safe, this ``__init__`` loads the real stdlib ``platform.py``
by path and re-exports its public names, so ``platform.system()``,
``platform.machine()`` etc. keep working for any library that imports
them, while ``platform.service`` / ``platform.http_api`` etc. resolve to
this package's submodules. Do not remove the proxy without renaming the
package.
"""
from __future__ import annotations

import os as _os
import sys as _sys


def _load_stdlib_platform() -> None:
    import importlib.util

    candidates = []
    for prefix in {getattr(_sys, "base_prefix", ""), _sys.prefix}:
        if prefix:
            candidates.append(_os.path.join(
                prefix, "lib",
                f"python{_sys.version_info.major}.{_sys.version_info.minor}",
                "platform.py"))
    # Also look beside the interpreter's stdlib via the os module path.
    candidates.append(_os.path.join(_os.path.dirname(_os.__file__), "platform.py"))
    for path in candidates:
        if path and _os.path.isfile(path):
            spec = importlib.util.spec_from_file_location(
                "_bridge_stdlib_platform", path)
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                for name, value in vars(module).items():
                    if name not in globals() and not name.startswith("__"):
                        globals()[name] = value
                return


try:
    _load_stdlib_platform()
except Exception:  # pragma: no cover - proxy is best-effort, package must import
    pass

__all__ = ["service", "http_api", "consent", "llm_keys", "errors", "db",
           "security", "billing", "mailer"]
__version__ = "0.1.0"
