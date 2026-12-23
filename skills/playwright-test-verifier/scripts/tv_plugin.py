"""pytest plugin for test-verifier: records what a UI test does and injects one breakage.

Loaded by verify.py (-p tv_plugin); settings come from the TV_CONFIG file.
It changes neither the project's code nor the server: every breakage lives inside the test process and the browser.
Values typed into fields are never recorded (they may be passwords).
"""
import ast
import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

import pytest

CFG = json.load(open(os.environ["TV_CONFIG"], encoding="utf-8"))
ROOT = os.path.realpath(CFG["root"])
MUTANT = CFG.get("mutant") or {}
HERE = os.path.realpath(__file__)

LOCATOR_ACTIONS = ["click", "dblclick", "check", "uncheck", "set_checked", "fill", "type", "press",
                   "press_sequentially", "clear", "select_option", "set_input_files", "tap", "hover",
                   "drag_to", "dispatch_event"]
PAGE_ACTIONS = ["click", "dblclick", "check", "uncheck", "set_checked", "fill", "type", "press",
                "select_option", "set_input_files", "tap", "hover", "drag_and_drop", "dispatch_event",
                "goto", "reload", "go_back", "go_forward"]
ACTIONS = {
    "Locator": LOCATOR_ACTIONS, "Page": PAGE_ACTIONS, "Frame": PAGE_ACTIONS,
    "ElementHandle": LOCATOR_ACTIONS, "Keyboard": ["press", "type", "insert_text"],
    "Mouse": ["click", "dblclick"], "FileChooser": ["set_files"],
}
WAITS = {
    "Locator": ["wait_for"],
    "Page": ["wait_for_selector", "wait_for_url", "wait_for_function"],
    "Frame": ["wait_for_selector", "wait_for_url", "wait_for_function"],
}
TELEMETRY = re.compile(r"(analytic|telemetr|metric|track|collect|sentry|beacon|/logs?\b|/events?\b)", re.I)


# ---------- state ----------
class State:
    def __init__(self):
        self.tests = {}
        self.order = []
        self.cur = None
        self.phase = None
        self.base_host = None
        self.blocked = None

    def begin(self, nodeid):
        self.cur = self.tests.setdefault(nodeid, {
            "nodeid": nodeid, "outcome": None, "phase": None, "message": "", "error_type": "",
            "duration": 0.0, "events": [], "applied": False, "seen": {}})
        if nodeid not in self.order:
            self.order.append(nodeid)

    def event(self, kind, name, label="", **extra):
        """Records an event of the call phase. The key is stable across runs: code location + repeat number."""
        if self.cur is None or self.phase != "call":
            return None
        stack = project_stack()
        inner = stack[0] if stack else ("?", 0)
        base = f"{kind}|{name}|{inner[0]}:{inner[1]}"
        n = self.cur["seen"].get(base, 0)
        self.cur["seen"][base] = n + 1
        ev = {"seq": len(self.cur["events"]), "kind": kind, "name": name, "label": label,
              "key": f"{base}#{n}", "where": [f"{f}:{l}" for f, l in reversed(stack)], **extra}
        self.cur["events"].append(ev)
        return ev


S = State()
_trees = {}


def project_stack():
    """Frames of the project's code, from the one nearest the call up to the test function."""
    out, f = [], sys._getframe(1)
    while f is not None:
        raw = f.f_code.co_filename
        path = os.path.realpath(raw)
        if not raw.startswith("<") and path != HERE and path.startswith(ROOT + os.sep) and "site-packages" not in path:
            out.append((os.path.relpath(path, ROOT), f.f_lineno))
        f = f.f_back
    return out


def can_be_swallowed(stack):
    """Whether any of the calls sits inside try/except or suppress()."""
    for rel, line in stack:
        path = os.path.join(ROOT, rel)
        if path not in _trees:
            spans = []
            try:
                for node in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
                    if isinstance(node, ast.Try) and node.handlers:
                        spans.append((node.body[0].lineno, node.body[-1].end_lineno))
                    elif isinstance(node, (ast.With, ast.AsyncWith)) and any(
                            "suppress" in ast.dump(i.context_expr) for i in node.items):
                        spans.append((node.body[0].lineno, node.body[-1].end_lineno))
            except (OSError, SyntaxError):
                pass
            _trees[path] = spans
        if any(a <= line <= b for a, b in _trees[path]):
            return True
    return False


# ---------- assert rewriting in page objects ----------
def register_project_modules():
    for d in dict.fromkeys([ROOT, os.getcwd()]):
        for name in sorted(os.listdir(d)):
            full = os.path.join(d, name)
            mod = name[:-3] if name.endswith(".py") else name
            if not mod.isidentifier() or mod in sys.modules or mod in ("venv", "env", "node_modules"):
                continue
            if name.endswith(".py") or (os.path.isdir(full) and any(
                    x.endswith(".py") for _, _, fs in list(os.walk(full))[:20] for x in fs)):
                pytest.register_assert_rewrite(mod)


register_project_modules()


# ---------- network helpers ----------
def norm_path(path):
    parts = []
    for p in path.split("/"):
        if re.fullmatch(r"\d+|[0-9a-fA-F-]{32,36}|(?=.*\d)[\w-]{20,}|(?=.*\d)[0-9a-f]{8,}", p):
            p = "*"
        parts.append(p)
    return "/".join(parts)


def site(host):
    if re.fullmatch(r"[\d.]+", host or "") or host == "localhost":
        return host
    return ".".join((host or "").split(".")[-2:])


def api_key(request):
    """'POST host/path' for the app's requests to its own backend, otherwise None."""
    try:
        method, kind, url = request.method, request.resource_type, urlsplit(request.url)
    except Exception:
        return None
    if method == "OPTIONS" or not (kind in ("fetch", "xhr") or (kind == "document" and method != "GET")):
        return None
    host = url.hostname or ""
    if site(host) not in {site(h.split(":")[0]) for h in CFG["allow_hosts"]}:
        return None
    if TELEMETRY.search(url.path):
        return None
    key = f"{method} {host}{norm_path(url.path)}"
    if "graphql" in url.path.lower():
        try:
            op = json.loads(request.post_data or "{}")
            op = op[0] if isinstance(op, list) else op
            name = op.get("operationName") or ""
            is_mut = (op.get("query") or "").lstrip().startswith("mutation")
            key += f" [{'mutation' if is_mut else 'query'} {name}]"
        except Exception:
            pass
    return key


def on_request(request):
    key = api_key(request)
    if key and S.phase == "call" and S.cur is not None:
        S.cur["events"].append({"seq": len(S.cur["events"]), "kind": "api", "name": key,
                                "label": key, "key": f"api|{key}", "where": []})


def empty_lists(data):
    """A copy of the response with every non-empty list emptied. Second value: whether anything changed."""
    if isinstance(data, list):
        return [], bool(data)
    if isinstance(data, dict):
        out, changed = {}, False
        for k, v in data.items():
            out[k], c = empty_lists(v)
            changed |= c
        return out, changed
    return data, False


def cors(request):
    origin = request.headers.get("origin")
    h = {"content-type": "application/json"}
    if origin:
        h.update({"access-control-allow-origin": origin, "access-control-allow-credentials": "true"})
    return h


def route_matches(request):
    return S.phase == "call" and api_key(request) == MUTANT.get("target")


def sync_route(route, request):
    if not route_matches(request):
        return route.fallback()
    if MUTANT["kind"] == "api_error":
        S.cur["applied"] = True
        return route.fulfill(status=500, headers=cors(request), body='{"error":"test-verifier"}')
    resp = route.fetch()
    try:
        data, changed = empty_lists(resp.json())
    except Exception:
        changed = False
    if not changed:
        return route.fulfill(response=resp)
    S.cur["applied"] = True
    route.fulfill(response=resp, json=data)


async def async_route(route, request):
    if not route_matches(request):
        return await route.fallback()
    if MUTANT["kind"] == "api_error":
        S.cur["applied"] = True
        return await route.fulfill(status=500, headers=cors(request), body='{"error":"test-verifier"}')
    resp = await route.fetch()
    try:
        data, changed = empty_lists(await resp.json())
    except Exception:
        changed = False
    if not changed:
        return await route.fulfill(response=resp)
    S.cur["applied"] = True
    await route.fulfill(response=resp, json=data)


def match_url(url):
    want = MUTANT.get("target", "").split(" ")
    u = urlsplit(url)
    return len(want) > 1 and f"{u.hostname}{norm_path(u.path)}" == want[1]


# ---------- Playwright interception ----------
class HostBlocked(RuntimeError):
    pass


def guard_host(url):
    u = urlsplit(url or "")
    if u.scheme in ("about", "data", "blob", "file"):
        return
    host = u.hostname or S.base_host
    if host and not any(host == h or host.endswith("." + h) for h in CFG["allow_hosts"]):
        S.blocked = host
        raise HostBlocked("test-verifier: host {host} is not allowed (--allow-host)".format(host=host))


def describe(obj, name, args):
    if name == "goto":
        u = urlsplit(str(args[0]) if args else "")
        return (u.hostname or "") + (u.path or "/")
    impl = getattr(obj, "_impl_obj", None)
    sel = getattr(impl, "_selector", None)
    if sel:
        return sel.replace("internal:", "")[:120]
    if type(obj).__name__ in ("Page", "Frame") and args and isinstance(args[0], str):
        return args[0][:120]
    if type(obj).__name__ == "Keyboard" and name == "press" and args:
        return str(args[0])[:30]
    return ""


async def _aresult(value):
    return value


async def _araise(exc):
    raise exc


def patch(cls, name, make):
    orig = getattr(cls, name, None)
    if orig is None:
        return
    new = make(orig)
    new.__name__, new.__doc__ = name, getattr(orig, "__doc__", None)
    setattr(cls, name, new)


def patch_api(mod, is_async):
    def action(cname, name):
        def make(orig):
            def w(self, *a, **k):
                __tracebackhide__ = True
                if name == "goto":
                    guard_host(a[0] if a else k.get("url"))
                ev = S.event("action", name, describe(self, name, a or tuple(k.values())[:1]))
                if ev and MUTANT.get("kind") == "drop" and ev["key"] == MUTANT["target"]:
                    S.cur["applied"] = True
                    value = [] if name == "select_option" else None
                    return _aresult(value) if is_async else value
                return orig(self, *a, **k)
            return w
        return make

    def wait(name):
        def make(orig):
            def w(self, *a, **k):
                __tracebackhide__ = True
                S.event("wait", name, describe(self, name, a))
                return orig(self, *a, **k)
            return w
        return make

    def check(name):
        def make(orig):
            def w(self, *a, **k):
                __tracebackhide__ = True
                ev = S.event("check", name, "expect", swallow=can_be_swallowed(project_stack()))
                if ev and MUTANT.get("kind") == "break_check" and ev["key"] == MUTANT["target"]:
                    S.cur["applied"] = True
                    exc = AssertionError("test-verifier: check deliberately failed")
                    if is_async:
                        return _araise(exc)
                    raise exc
                return orig(self, *a, **k)
            return w
        return make

    for cname, names in ACTIONS.items():
        cls = getattr(mod, cname, None)
        for n in names if cls else []:
            patch(cls, n, action(cname, n))
    for cname, names in WAITS.items():
        cls = getattr(mod, cname, None)
        for n in names if cls else []:
            patch(cls, n, wait(n))
    for cname in ("LocatorAssertions", "PageAssertions", "APIResponseAssertions"):
        cls = getattr(mod, cname, None)
        for n in [x for x in dir(cls) if x.startswith(("to_", "not_to_"))] if cls else []:
            patch(cls, n, check(n))

    limit = CFG.get("timeout_ms")

    def setup_sync(ctx):
        ctx.on("request", on_request)
        if limit:
            ctx.set_default_timeout(limit)
        if MUTANT.get("kind", "").startswith("api_"):
            ctx.route(match_url, sync_route)

    async def setup_async(ctx):
        ctx.on("request", on_request)
        if limit:
            ctx.set_default_timeout(limit)
        if MUTANT.get("kind", "").startswith("api_"):
            await ctx.route(match_url, async_route)

    def factory(get_ctx):
        def make(orig):
            def remember(k):
                if k.get("base_url"):
                    S.base_host = urlsplit(k["base_url"]).hostname

            def w(self, *a, **k):
                remember(k)
                res = orig(self, *a, **k)
                setup_sync(get_ctx(res))
                return res

            async def aw(self, *a, **k):
                remember(k)
                res = await orig(self, *a, **k)
                await setup_async(get_ctx(res))
                return res
            return aw if is_async else w
        return make

    patch(mod.Browser, "new_context", factory(lambda r: r))
    patch(mod.Browser, "new_page", factory(lambda r: r.context))
    patch(mod.BrowserType, "launch_persistent_context", factory(lambda r: r))

    if limit:
        for cname in ("BrowserContext", "Page"):
            def make(orig):
                def w(self, timeout):
                    return orig(self, min(timeout, limit) if timeout else limit)
                return w
            patch(getattr(mod, cname), "set_default_timeout", make)


import playwright.async_api._generated as _agen  # noqa: E402
import playwright.sync_api._generated as _sgen  # noqa: E402

patch_api(_sgen, False)
patch_api(_agen, True)


# ---------- pytest hooks ----------
def pytest_assertion_pass(item, lineno, orig, expl):
    """A plain assert (in tests and page objects) passed. This is also where it can be failed on purpose."""
    __tracebackhide__ = True
    ev = S.event("check", "assert", orig[:120], swallow=can_be_swallowed(project_stack()))
    if ev and MUTANT.get("kind") == "break_check" and ev["key"] == MUTANT["target"]:
        S.cur["applied"] = True
        raise AssertionError("test-verifier: check deliberately failed")


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(items):
    for it in items:  # auto-reruns hide flakiness
        it.own_markers[:] = [m for m in it.own_markers if m.name != "flaky"]
    if CFG.get("reverse"):
        items.reverse()
    S.collected = [i.nodeid for i in items]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item):
    S.begin(item.nodeid)
    yield
    S.cur, S.phase = None, None


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    if CFG.get("timeout_ms"):
        for mod in ("sync_api", "async_api"):
            try:
                getattr(__import__(f"playwright.{mod}", fromlist=["expect"]), "expect").set_options(
                    timeout=min(CFG["timeout_ms"], 5000))
            except Exception:
                pass
    S.phase = "call"
    start = time.time()
    yield
    S.phase = "after"
    if S.cur is not None:
        S.cur["duration"] = round(time.time() - start, 2)


def clean(text):
    """The first meaningful lines of the error. 'Call log' is cut off: it shows typed values."""
    text = str(text).split("Call log:")[0].strip()
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    return " / ".join(lines[:3])[:240]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    out = yield
    rep = out.get_result()
    t = S.tests.get(item.nodeid)
    if t is None:
        return
    if hasattr(rep, "wasxfail"):
        t.update(outcome="skipped", phase=rep.when, message=f"xfail: {rep.wasxfail}")
    elif rep.failed and t["outcome"] != "failed":
        t.update(outcome="failed", phase=rep.when)
        if call.excinfo is not None:
            t["error_type"] = call.excinfo.type.__name__
            t["message"] = clean(call.excinfo.value)
    elif rep.skipped:
        reason = rep.longrepr[2] if isinstance(rep.longrepr, tuple) else str(rep.longrepr)
        t.update(outcome="skipped", phase=rep.when, message=clean(reason))
    elif rep.when == "call" and t["outcome"] is None:
        t["outcome"] = "passed"


def pytest_sessionfinish(session, exitstatus):
    for t in S.tests.values():
        t.pop("seen", None)
    json.dump({"collected": getattr(S, "collected", []), "tests": [S.tests[n] for n in S.order],
               "blocked": S.blocked, "exit": int(exitstatus)},
              open(CFG["out"], "w", encoding="utf-8"), ensure_ascii=False)
