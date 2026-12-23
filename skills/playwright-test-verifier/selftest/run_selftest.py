#!/usr/bin/env python3
"""Self-test: runs verify.py on the demo tests and compares the verdicts with expected.json.

  python selftest/run_selftest.py              (the project's venv Python; nothing leaves localhost)
  python selftest/run_selftest.py --runs 3     (extra arguments go to verify.py)
"""
import json
import os
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp(prefix="tv-selftest-")
env = dict(os.environ, TV_SELFTEST_COUNTER=os.path.join(tmp, "counter"))
rc = subprocess.call([sys.executable, os.path.join(here, "..", "scripts", "verify.py"), "tests", "--root", here,
                      "--allow-host", "127.0.0.1", "--timeout", "2500", "--out", tmp, *sys.argv[1:]], env=env)
if rc:
    sys.exit(rc)
want = json.load(open(os.path.join(here, "expected.json"), encoding="utf-8"))
got = {x["func"]: x["verdict"] for x in json.load(open(os.path.join(tmp, "report.json"), encoding="utf-8"))["tests"]}
bad = ["  {k}: expected {want}, got {got}".format(k=k, want=v, got=got.get(k)) for k, v in want.items() if got.get(k) != v]
print("\nSelf-test: {ok} of {n} verdicts match".format(ok=len(want) - len(bad), n=len(want)))
print("\n".join(bad))
sys.exit(1 if bad else 0)
