#!/usr/bin/env python3
"""Finds checks that check nothing in Python Playwright tests. Runs nothing.

  python static_check.py tests/            # as text
  python static_check.py tests/ --json     # for verify.py
"""
import argparse
import ast
import json
import os
import re
import sys

STATE = {"is_visible", "is_hidden", "is_enabled", "is_disabled", "is_checked", "is_editable"}
LOCATORS = {"locator", "get_by_role", "get_by_text", "get_by_label", "get_by_test_id",
            "get_by_placeholder", "get_by_alt_text", "get_by_title", "nth", "filter", "first", "last"}
HELPER = re.compile(r"(assert|check|verify|should|expect|validate|ensure)", re.I)

RULES = {
    "no-check": ("high", "the test has no checks at all"),
    "expect-no-matcher": ("high", "expect(...) without a matcher (.to_be_visible() etc.) checks nothing"),
    "not-called": ("high", "the method is not called: missing ()"),
    "not-awaited": ("high", "no await: the check never runs"),
    "always-true": ("high", "the condition is always true"),
    "result-ignored": ("high", "the result of is_...() goes nowhere, this is not a check"),
    "swallowed": ("high", "the check's error is swallowed in except"),
    "duplicate": ("high", "a test with this name already exists above, the first one never runs"),
    "conditional": ("medium", "check inside if: it may not run"),
    "loop": ("medium", "checks only inside a loop: they don't run on an empty list"),
    "sleep": ("low", "hard sleep instead of waiting for a condition"),
    "skip-no-reason": ("low", "skip/xfail without a reason"),
}


def name_of(call):
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def is_expect(node):
    return isinstance(node, ast.Call) and name_of(node) == "expect"


def is_matcher_ref(node):
    return (isinstance(node, ast.Attribute) and node.attr.startswith(("to_", "not_to_"))
            and is_expect(node.value))


def is_check(node):
    if isinstance(node, ast.Assert):
        return True
    if isinstance(node, ast.Call):
        if is_matcher_ref(node.func):
            return True
        n = name_of(node)
        if n in ("raises", "fail", "wait_for", "wait_for_selector", "wait_for_url"):
            return True
        return bool(HELPER.search(n)) and n not in ("expect", "check", "uncheck", "set_checked") \
            and not n.startswith("expect_")
    return False


def always_true(t):
    if isinstance(t, ast.Constant):
        return bool(t.value)
    if isinstance(t, ast.Tuple):
        return bool(t.elts)
    if isinstance(t, ast.BoolOp) and isinstance(t.op, ast.Or):
        return any(always_true(v) for v in t.values)
    if isinstance(t, ast.Call) and name_of(t) in LOCATORS:
        return True
    if isinstance(t, ast.Attribute) and t.attr in ("first", "last"):
        return True
    if isinstance(t, ast.Compare) and len(t.ops) == 1:
        a, b, op = t.left, t.comparators[0], t.ops[0]
        if isinstance(op, (ast.Eq, ast.Is)) and ast.dump(a) == ast.dump(b):
            return True
        if isinstance(op, ast.GtE) and isinstance(b, ast.Constant) and b.value == 0 and (
                isinstance(a, ast.Call) and name_of(a) in ("len", "count")):
            return True
        if isinstance(op, ast.IsNot) and isinstance(b, ast.Constant) and b.value is None and (
                isinstance(a, ast.Call) and name_of(a) in LOCATORS):
            return True
    return False


def reraises(handler):
    return any(isinstance(n, ast.Raise) or isinstance(n, ast.Assert) or
               (isinstance(n, ast.Call) and name_of(n) in ("fail", "exit")) for n in ast.walk(handler))


def check_function(fn, add):
    is_async = isinstance(fn, ast.AsyncFunctionDef)
    parents = {c: p for p in ast.walk(fn) for c in ast.iter_child_nodes(p)}
    checks = [n for n in ast.walk(fn) if is_check(n)]
    real = [c for c in checks if not (isinstance(c, ast.Assert) and always_true(c.test))]
    if fn.name.startswith("test") and not real:
        add("no-check", fn)

    unconditional = 0
    for c in real:
        p, inside_if, inside_loop = c, False, False
        while p in parents:
            child, p = p, parents[p]
            if isinstance(p, ast.If) and child is not p.test:
                inside_if = True
            if isinstance(p, (ast.For, ast.AsyncFor)):
                inside_loop = True
        if inside_if:
            add("conditional", c)
        if not inside_if and not inside_loop:
            unconditional += 1
    if real and not unconditional and any(True for c in real) and not any(
            isinstance(n, ast.If) for n in ast.walk(fn)):
        add("loop", real[0])

    for n in ast.walk(fn):
        if isinstance(n, ast.Expr):
            v = n.value
            if is_expect(v):
                add("expect-no-matcher", n)
            elif is_matcher_ref(v):
                add("not-called", n)
            elif isinstance(v, ast.Call) and name_of(v) in STATE:
                add("result-ignored", n)
            elif is_async and isinstance(v, ast.Call) and is_matcher_ref(v.func):
                add("not-awaited", n)
            elif isinstance(v, ast.Await) and isinstance(v.value, ast.Call) and name_of(v.value) in STATE:
                add("result-ignored", n)
        if isinstance(n, ast.Assert):
            t = n.test.operand if isinstance(n.test, ast.UnaryOp) else n.test
            if isinstance(t, ast.Attribute) and t.attr in STATE:
                add("not-called", n)
            elif is_async and isinstance(t, ast.Call) and name_of(t) in STATE:
                add("not-awaited", n)
            elif always_true(n.test):
                add("always-true", n)
        if isinstance(n, ast.Try) and any(is_check(x) for b in n.body for x in ast.walk(b)):
            for h in n.handlers:
                names = ast.dump(h.type) if h.type else "Exception"
                if re.search(r"AssertionError|'Exception'|BaseException|Exception$|'Error'", names) \
                        and not reraises(h):
                    add("swallowed", h)
        if isinstance(n, ast.Call) and (name_of(n) == "wait_for_timeout" or (
                name_of(n) == "sleep" and "time" in ast.dump(n.func) + "asyncio")):
            add("sleep", n)
    for d in fn.decorator_list:
        src = ast.unparse(d)
        if re.search(r"mark\.(skip|xfail)\b", src) and "reason" not in src and not (
                isinstance(d, ast.Call) and d.args):
            add("skip-no-reason", d)


def check_file(path, root):
    rel = os.path.relpath(path, root)
    try:
        tree = ast.parse(open(path, encoding="utf-8").read())
    except SyntaxError as e:
        return [{"file": rel, "line": e.lineno or 0, "test": "", "rule": "syntax", "severity": "high",
                 "message": "the file does not parse: {msg}".format(msg=e.msg)}]
    out = []

    def scan(body):
        seen = {}
        for n in body:
            if isinstance(n, ast.ClassDef):
                scan(n.body)
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue

            def add(rule, node, fn=n):
                sev, msg = RULES[rule]
                out.append({"file": rel, "line": node.lineno, "test": fn.name, "rule": rule,
                            "severity": sev, "message": msg})
            if n.name.startswith("test"):
                if n.name in seen:
                    add("duplicate", n)
                seen[n.name] = 1
            check_function(n, add)
    scan(tree.body)
    uniq = {(f["file"], f["line"], f["rule"]): f for f in out}
    return sorted(uniq.values(), key=lambda f: (f["file"], f["line"]))


def collect_files(paths):
    files = []
    for p in paths:
        p = p.split("::")[0]
        if os.path.isfile(p):
            files.append(p)
        for d, dirs, names in os.walk(p):
            dirs[:] = [x for x in dirs if x not in ("node_modules", "venv", ".venv", "__pycache__", ".git")]
            files += [os.path.join(d, n) for n in names if n.endswith(".py")]
    return sorted(set(map(os.path.realpath, files)))


def run(paths, root):
    return [f for p in collect_files(paths) for f in check_file(p, os.path.realpath(root))]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    found = run(a.paths, a.root)
    if a.json:
        json.dump(found, sys.stdout, ensure_ascii=False, indent=1)
    else:
        for f in found:
            print(f"{f['severity']:<6} {f['file']}:{f['line']} {f['test']}: {f['message']}")
        print("Found: {n}".format(n=len(found)))
