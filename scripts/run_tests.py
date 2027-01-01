#!/usr/bin/env python3
"""Run every test_*.py in its OWN process and report honestly.

Several suites set platform env vars + temp DB paths at import time;
running them in one unittest process lets the first suite's env/DB
leak into later suites (observed: demo/fail-closed/hosted-flow tests
pass per-file but can fail in a shared process). Process isolation
is the fix — each file gets a clean interpreter, like CI would.

Usage:
  python3 scripts/run_tests.py                # all test_*.py
  python3 scripts/run_tests.py test_gap_slots # subset (names or paths)
Exit 1 if any file fails. Per-file output is shown on failure.
"""
import os
import tempfile
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    args = sys.argv[1:]
    if args:
        files = []
        for arg in args:
            name = arg if arg.endswith(".py") else arg + ".py"
            path = ROOT / name
            if not path.is_file():
                print(f"no such test file: {name}")
                return 2
            files.append(path)
    else:
        files = sorted(ROOT.glob("test_*.py"))
    passed, failed = [], []
    for path in files:
        start = time.time()
        # Three diagnostics have a script entry point and no unittest cases.
        standalone = path.stem in {"test_all_banks", "test_baidu_direct", "test_baidu_benchmark"}
        command = [sys.executable, str(path)] if standalone else [
            sys.executable, "-m", "unittest", path.stem]
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, OLLAMA_HOST="http://127.0.0.1:9",
                       TALLYBRIDGE_PHASE2_STATE=f"{tmp}/phase2.json",
                       TALLYBRIDGE_PHASE4_STATE=f"{tmp}/phase4.json")
            if path.stem.startswith("test_ai_"):
                subprocess.run([sys.executable, "-c",
                    "from ecosystem_phase2 import load_phase2_demo; load_phase2_demo()"],
                    cwd=ROOT, env=env, check=True)
            proc = subprocess.run(command, env=env, cwd=ROOT, capture_output=True,
                                  text=True, timeout=900)
        elapsed = time.time() - start
        # unittest summary goes to stderr: "Ran N tests" + OK/FAILED.
        summary = [ln for ln in proc.stderr.splitlines()
                   if ln.startswith(("Ran ", "OK", "FAILED"))]
        status = "PASS" if proc.returncode == 0 else "FAIL"
        print(f"{status} {path.name} ({elapsed:.1f}s) "
              + " ".join(summary))
        if proc.returncode == 0:
            passed.append(path.name)
        else:
            failed.append(path.name)
            tail = (proc.stdout + proc.stderr).splitlines()[-40:]
            print("\n".join("    " + ln for ln in tail))
    print(f"\n{len(passed)} passed, {len(failed)} failed"
          + (f": {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
