#!/usr/bin/env python3
"""Tests for your tests: checks that Playwright + pytest UI E2E tests actually catch bugs.

Run it with the same Python that runs the tests (the project's venv), from the project root:

  python verify.py tests/test_login.py --plan                              # runs nothing
  python verify.py tests/test_login.py --allow-host staging.example.com    # full check

Stages: static scan -> N runs in a row -> reverse order -> each test alone -> breakages.
Output: <out>/report.md and <out>/report.json
"""
import argparse
import importlib.util
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import static_check  # noqa: E402

CLICKS = {"click", "dblclick", "check", "uncheck", "set_checked", "press", "select_option", "tap",
          "set_input_files", "set_files", "drag_to", "drag_and_drop", "dispatch_event"}
CLEANUP = re.compile(r"(close|cancel|log.?out|sign.?out|delete|remove|dismiss)", re.I)
ACTION_LABELS = {
    "goto": "navigation to",
    "fill": "typing into",
    "type": "typing into",
    "press_sequentially": "typing into",
    "click": "click on",
    "dblclick": "double click on",
    "check": "checking",
    "uncheck": "unchecking",
    "press": "key press",
    "select_option": "selecting in",
    "hover": "hover over",
    "reload": "page reload",
    "set_input_files": "file upload to",
    "clear": "clearing",
}
REPORTERS = ["pytest_testrail", "pytest_testrail_client", "trcli", "pytest_reportportal", "allure_pytest",
             "browserstack_sdk", "pytest_jira_xray", "qase", "testit_adapter_pytest", "pytest_zephyr_scale"]


def has(mod):
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


class Runner:
    def __init__(self, a):
        self.a = a
        self.root = os.path.realpath(a.root)
        self.tmp = tempfile.mkdtemp(prefix="test-verifier-")
        self.n = 0
        self.runs = 0

    def pytest(self, targets, timeout=None, collect=False, **cfg):
        """One pytest run with the plugin. Returns its JSON or {'timeout': True}."""
        self.n += 1
        base = os.path.join(self.tmp, f"run{self.n}")
        out = base + ".json"
        conf = {"root": self.root, "out": out, "allow_hosts": self.a.allow_host, **cfg}
        with open(base + ".cfg", "w", encoding="utf-8") as f:
            json.dump(conf, f)
        env = dict(os.environ, TV_CONFIG=base + ".cfg", PYTHONPYCACHEPREFIX=os.path.join(self.tmp, "pyc"))
        env["PYTHONPATH"] = os.pathsep.join([HERE] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        cmd = [sys.executable, "-m", "pytest", "-p", "tv_plugin", "-p", "no:cacheprovider",
               "-o", "enable_assertion_pass_hook=true", "-q"]
        if has("xdist"):
            cmd += ["-n", "0"]
        if has("pytest_rerunfailures"):
            cmd += ["--reruns", "0"]
        if has("pytest_playwright") or has("pytest_playwright_asyncio"):
            cmd += ["--output", base + "-artifacts", "--tracing", "off", "--video", "off", "--screenshot", "off"]
        if has("allure_pytest"):
            cmd += ["--alluredir", base + "-allure"]
        if collect:
            cmd.append("--collect-only")
        else:
            self.runs += 1
        cmd += shlex.split(self.a.pytest_args) + list(targets)
        with open(base + ".log", "w", encoding="utf-8") as log:
            p = subprocess.Popen(cmd, cwd=self.root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                 start_new_session=True)
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (AttributeError, ProcessLookupError):
                    p.kill()
                p.wait()
                return {"timeout": True, "tests": [], "log": base + ".log"}
        if not os.path.exists(out):
            tail = open(base + ".log", encoding="utf-8", errors="replace").read()[-1500:]
            sys.exit("pytest did not start:\n{tail}".format(tail=tail))
        res = json.load(open(out, encoding="utf-8"))
        res["log"] = base + ".log"
        if res.get("blocked"):
            sys.exit(("STOP: the test opens {host}, and this host is not allowed. The page was not opened.\n"
                       "If this is a test environment, add --allow-host {host}. Never run against production.").format(host=res["blocked"]))
        return res

    def one(self, nodeid, **kw):
        r = self.pytest([nodeid], **kw)
        if r.get("timeout"):
            return {"nodeid": nodeid, "outcome": "timeout", "phase": "call", "message": "the run hung",
                    "events": [], "applied": True, "duration": 0}
        return r["tests"][0] if r["tests"] else {
            "nodeid": nodeid, "outcome": "missing", "phase": "setup", "message": "the test was not collected on its own",
            "events": [], "applied": False, "duration": 0}


# ---------- breakages ----------
def place(ev):
    return " → ".join(ev["where"][-1:] if len(ev["where"]) < 2 else [ev["where"][0], ev["where"][-1]])


def human(ev):
    if ev["kind"] == "api":
        return ev["label"]
    return f"{ACTION_LABELS.get(ev['name'], ev['name'])} {ev['label']}".strip()


def key_action(events):
    """The action the test exists for: the last click, except cleanup after the checks."""
    clicks = [e for e in events if e["kind"] == "action" and e["name"] in CLICKS]
    checks = [e["seq"] for e in events if e["kind"] in ("check", "wait")]
    last_check = max(checks, default=-1)
    for e in reversed(clicks):
        if e["seq"] > last_check and CLEANUP.search(e["label"]) and any(c["seq"] < last_check for c in clicks):
            continue
        return e
    return None


def build_mutants(events):
    """Breakages ordered by importance. Each one imitates a real product bug."""
    acts = [e for e in events if e["kind"] == "action"]
    key = key_action(events)
    checks = [e["seq"] for e in events if e["kind"] in ("check", "wait")]
    last_check = max(checks, default=-1)
    out = []
    if key:
        out.append({"kind": "drop", "target": key["key"], "ev": key, "main": True,
                    "what": "broken {what}".format(what=human(key))})
    for e in events:
        if e["kind"] == "check" and e.get("swallow"):
            out.append({"kind": "break_check", "target": e["key"], "ev": e, "main": True,
                        "what": "failed check {name}".format(name=e["name"])})
    apis = {}
    for e in events:
        if e["kind"] == "api":
            apis.setdefault(e["name"], e)
            apis[e["name"]] = {**apis[e["name"]], "last": e["seq"]}
    reads, writes = [], []
    for name, e in apis.items():
        is_read = name.startswith(("GET ", "HEAD ")) or "[query" in name
        main = bool(not is_read and key and e["last"] > key["seq"])
        m = {"kind": "api_empty" if is_read else "api_error", "target": name, "ev": e, "main": main, "read": is_read,
             "what": "empty list from {api}".format(api=name) if is_read else "500 error from {api}".format(api=name)}
        (reads if is_read else writes).append(m)
    out += writes
    if not key:  # the test only opens a page: the data on it is what it checks
        out += reads
    for i, e in enumerate(acts):
        nxt = acts[i + 1] if i + 1 < len(acts) else None
        focus_only = e["name"] == "click" and nxt and nxt["label"] == e["label"] and nxt["name"] in (
            "fill", "type", "press_sequentially", "clear")
        if e is key or focus_only or e["name"] == "hover":
            continue
        out.append({"kind": "drop", "target": e["key"], "ev": e, "main": False,
                    "tail": e["seq"] > last_check, "what": "broken {what}".format(what=human(e))})
    return out + (reads if key else [])


def run_mutant(r, nodeid, m, timeout_ms, hard):
    res = r.one(nodeid, timeout=hard, timeout_ms=timeout_ms, mutant={"kind": m["kind"], "target": m["target"]})
    if res["outcome"] == "failed" and res["phase"] == "setup":  # the environment failed, not the breakage
        res = r.one(nodeid, timeout=hard, timeout_ms=timeout_ms,
                    mutant={"kind": m["kind"], "target": m["target"]})
    if not res["applied"]:
        status = "n/a"
    elif res["outcome"] == "timeout" or (res["outcome"] == "failed" and res["phase"] == "call"):
        status = "killed"
    elif res["outcome"] == "passed":
        status = "survived"
    else:
        status = "n/a"
    return {**{k: v for k, v in m.items() if k != "ev"}, "status": status, "where": place(m["ev"]),
            "message": res["message"]}


def mutate(r, nodeid, events, base_duration, timeout_ms):
    a = r.a
    todo = build_mutants(events)
    limit = len(todo) if a.all else a.max_mutants
    chosen, skipped = todo[:limit], todo[limit:]
    hard = max(90, base_duration * 4 + timeout_ms / 1000 * 4 + 30)
    done = []
    for m in chosen:
        res = run_mutant(r, nodeid, m, timeout_ms, hard)
        done.append(res)
        if m["kind"] == "api_empty" and res["status"] != "killed":  # empty list unnoticed: will a full failure be?
            if res["status"] == "n/a":
                done.pop()
            m2 = {**m, "kind": "api_error", "what": "500 error from {api}".format(api=m["target"])}
            done.append(run_mutant(r, nodeid, m2, timeout_ms, hard))
        print("." if done[-1]["status"] == "killed" else "!" if done[-1]["status"] == "survived" else "-",
              end="", flush=True)
    return done, len(skipped)


# ---------- verdict ----------
def verdict(rec):
    """(verdict code, reasons). Order matters: first what makes the other results meaningless."""
    outs = rec["runs"]
    high = [f for f in rec["static"] if f["severity"] == "high"]
    why_static = [f"{f['file']}:{f['line']}: {f['message']}" for f in high]
    if all(o == "skipped" for o in outs):
        return "SKIPPED", [rec["message"] or "skip"]
    if all(o != "passed" for o in outs):
        return "FAILING", [rec["message"]] + why_static
    if any(o != "passed" for o in outs):
        return "FLAKY", ["passed {ok} of {n} identical runs: {msg}".format(ok=outs.count("passed"), n=len(outs),
                             msg=rec["message"])] + why_static
    if rec.get("solo") == "failed":
        return "DEPENDENT", ["passes with the others, fails on its own: {msg}".format(msg=rec["solo_message"])] + why_static
    if rec.get("reverse") == "failed":
        return "DEPENDENT", ["fails when the tests run in reverse order: {msg}".format(msg=rec["reverse_message"])] + why_static
    checks = [e for e in rec["events"] if e["kind"] in ("check", "wait")]
    survived = [m for m in rec["mutants"] if m["status"] == "survived"]
    reasons = []
    if not checks:
        reasons.append("no check ran during the test")
    for m in survived:
        if m["main"]:
            reasons.append("the test stayed green despite: {what} ({where})".format(what=m["what"],
                                 where=m["where"] or "network"))
    if reasons:
        return "FALSE_GREEN", reasons + why_static
    # A test need not notice background GETs (profile, notifications). But if it only looks at a page
    # and notices no missing data at all, it does not check the data.
    reads = [m for m in rec["mutants"] if m.get("read") and m["status"] in ("killed", "survived")]
    blind = bool(reads) and not key_action(rec["events"]) and all(m["status"] == "survived" for m in reads)
    weak = [m for m in survived if blind or not m.get("read")]
    if weak or high:
        return "WEAK", ["did not notice: {what}".format(what=m["what"]) + (f" ({m['where']})" if m["where"] else "") +
                        (" [after the last check]" if m.get("tail") else "") for m in weak] + why_static
    if not any(m["status"] == "killed" for m in rec["mutants"]):
        return "UNVERIFIED", ["no breakage could be applied"]
    return "RELIABLE", []


ORDER = ["FALSE_GREEN", "FAILING", "FLAKY", "DEPENDENT", "WEAK", "UNVERIFIED", "SKIPPED", "RELIABLE"]


def write_report(a, tests, static, meta):
    os.makedirs(a.out, exist_ok=True)
    for rec in tests:
        rec["verdict_label"] = rec["verdict"].replace("_", " ")
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "tests": tests, "static": static}, f, ensure_ascii=False, indent=1)
    good = sum(rec["verdict"] == "RELIABLE" for rec in tests)
    L = ["# Test check: {good} of {n} reliable".format(good=good, n=len(tests)), "",
         "pytest runs: {runs}, time: {min} min. Repeats: {rep}. Hosts: {hosts}.".format(runs=meta["pytest_runs"],
           min=meta["minutes"], rep=a.runs, hosts=", ".join(a.allow_host)), "",
         "| Test | Runs | Alone | Reversed | Breakages caught | Verdict |", "|---|---|---|---|---|---|"]
    ok = {"passed": "yes", "failed": "no", "skipped": "–", None: "–"}
    tests = sorted(tests, key=lambda rec: ORDER.index(rec["verdict"]))
    for rec in tests:
        real = [m for m in rec["mutants"] if m["status"] == "killed" or (
            m["status"] == "survived" and (not m.get("read") or any(m["what"] in x for x in rec["reasons"])))]
        cell = f"{sum(m['status'] == 'killed' for m in real)}/{len(real)}" if real else "–"
        if rec["not_run"]:
            cell += " ({n} not run)".format(n=rec["not_run"])
        L.append(f"| `{rec['nodeid'].split('::', 1)[-1]}` | {rec['runs'].count('passed')}/{len(rec['runs'])} | "
                 f"{ok.get(rec.get('solo'), 'no')} | {ok.get(rec.get('reverse'), 'no')} | {cell} | "
                 f"**{rec['verdict_label']}** |")
    L += ["", "## What is wrong", ""]
    for rec in tests:
        if rec["reasons"]:
            L.append(f"### `{rec['nodeid']}`: {rec['verdict_label']}")
            L += [""] + [f"- {x}" for x in dict.fromkeys(rec["reasons"])] + [""]
    info = {}
    for rec in tests:
        for m in rec["mutants"]:
            if m.get("read") and m["status"] == "survived" and not any(m["what"] in x for x in rec["reasons"]):
                info.setdefault(m["what"], []).append(rec["func"])
    if info:
        L += ["## FYI: the tests don't notice when this data is missing", "",
              "Fine for background requests. Bad if the test is meant to check exactly this data.", ""]
        L += [f"- {w}: {', '.join(sorted(set(fs)))}" for w, fs in info.items()] + [""]
    rest = [f for f in static if f["severity"] != "high" or not any(
        rec["file"] == f["file"] and rec["func"] == f["test"] for rec in tests)]
    if rest:
        L += ["## Code findings", ""]
        L += [f"- {f['file']}:{f['line']} `{f['test']}`: {f['message']}" for f in rest] + [""]
    path = os.path.join(a.out, "report.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="+", help="test files, folders or node ids")
    ap.add_argument("--root", default=".", help="project root, where pytest is normally run from")
    ap.add_argument("--allow-host", action="append", default=[],
                    help="allowed host (and its subdomains); repeat for several")
    ap.add_argument("--runs", type=int, default=5, help="repeats to check stability")
    ap.add_argument("--max-mutants", type=int, default=12, help="breakages per test")
    ap.add_argument("--all", action="store_true", help="all breakages, no limit")
    ap.add_argument("--timeout", type=int, default=8000, help="Playwright timeout during breakages, ms")
    ap.add_argument("--jobs", type=int, default=1, help="tests in parallel (only if they share no data)")
    ap.add_argument("--pytest-args", default="", help="extra pytest arguments as one string")
    ap.add_argument("--out", default="test-verifier-report")
    ap.add_argument("--plan", action="store_true", help="show the plan, run no tests")
    a = ap.parse_args()
    a.root, a.out = os.path.realpath(a.root), os.path.realpath(a.out)
    for mod in ("pytest", "playwright"):
        if not has(mod):
            sys.exit("This Python has no {mod}: {exe}\nRun the Python from the project's venv.".format(mod=mod, exe=sys.executable))
    started = time.time()
    r = Runner(a)
    paths = [os.path.join(a.root, x.split("::")[0]) for x in a.targets]
    static = static_check.run(paths, a.root)
    col = r.pytest(a.targets, collect=True)
    ids = col["collected"]
    if not ids:
        sys.exit("pytest found no tests:\n{log}".format(log=open(col["log"], encoding="utf-8").read()[-1500:]))
    print("Tests: {n}. Code findings: {s}.".format(n=len(ids), s=len(static)))
    if a.plan:
        for f in static:
            print(f"  {f['severity']:<6} {f['file']}:{f['line']} {f['test']}: {f['message']}")
        reps = [m for m in REPORTERS if has(m)]
        if reps:
            print("Reporters installed: {r}. Make sure they won't upload dozens of runs.".format(r=", ".join(reps)))
        print("Plan: {runs} full runs + 1 reversed run + up to {single} single-test runs.".format(runs=a.runs, single=len(ids) * (a.max_mutants + 1)))
        return
    if not a.allow_host:
        sys.exit("Pass --allow-host with your test environment. Nothing runs without it, so production stays safe.")

    print("Repeats ({n})".format(n=a.runs), end=" ", flush=True)
    group = []
    for _ in range(a.runs):
        group.append({x["nodeid"]: x for x in r.pytest(a.targets)["tests"]})
        print(".", end="", flush=True)
    rev = {}
    if len(ids) > 1:
        rev = {x["nodeid"]: x for x in r.pytest(a.targets, reverse=True)["tests"]}
        print(" reversed order .", end="")
    print()

    def examine(nid):
        rs = [g.get(nid, {"outcome": "missing", "events": [], "message": "missing from the run", "duration": 0})
              for g in group]
        path = nid.split("::")[0]
        file = os.path.relpath(os.path.join(a.root, path), a.root)
        func = nid.split("::")[-1].split("[")[0]
        passed = [x for x in rs if x["outcome"] == "passed"]
        bad = [x for x in rs if x["outcome"] != "passed"]
        rec = {"nodeid": nid, "file": file, "func": func, "runs": [x["outcome"] for x in rs],
               "message": bad[0]["message"] if bad else "", "events": passed[0]["events"] if passed else [],
               "mutants": [], "not_run": 0, "solo": None, "reverse": None,
               "static": [f for f in static if f["file"] == file and f["test"] == func]}
        if nid in rev:
            rec["reverse"], rec["reverse_message"] = rev[nid]["outcome"], rev[nid]["message"]
        if not bad:
            ms, solo = a.timeout, None
            while True:  # control run: with no breakage and a short timeout the test must be green
                solo = r.one(nid, timeout_ms=ms)
                if solo["outcome"] == "passed" or ms >= 30000:
                    break
                ms = min(30000, ms * 2)
            if solo["outcome"] != "passed":
                solo = r.one(nid)
            rec["solo"], rec["solo_message"] = ("passed" if solo["outcome"] == "passed" else "failed"), solo["message"]
            if rec["solo"] == "passed" and rec["reverse"] in (None, "passed"):
                rec["mutants"], rec["not_run"] = mutate(r, nid, solo["events"], solo["duration"], ms)
        rec["verdict"], rec["reasons"] = verdict(rec)
        print(f" {rec['verdict'].replace('_', ' '):<14} {nid}", flush=True)
        return rec

    with ThreadPoolExecutor(max(1, a.jobs)) as ex:
        tests = list(ex.map(examine, ids))
    meta = {"pytest_runs": r.runs, "minutes": round((time.time() - started) / 60, 1), "logs": r.tmp}
    print("\nReport:", write_report(a, tests, static, meta))
    print("Run logs:", r.tmp)


if __name__ == "__main__":
    main()
