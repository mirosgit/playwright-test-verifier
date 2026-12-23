#!/usr/bin/env python3
"""Rebuilds assets/demo.gif from real runs: real app, real pytest, real verify.py output.

  pip install pytest playwright pytest-playwright pillow && playwright install chromium
  python demo/make_gif.py
"""
import base64
import html
import io
import os
import re
import subprocess
import sys
import tempfile
import threading

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SKILL = os.path.join(REPO, "skills", "playwright-test-verifier")
sys.path.insert(0, os.path.join(SKILL, "selftest"))
import app  # noqa: E402

CSS = """*{box-sizing:border-box;margin:0}body{width:960px;height:520px;background:#f3f1ec;color:#1d2327;
font:16px/1.5 system-ui,sans-serif;padding:26px 30px}h1{font-size:25px;line-height:1.25;height:50px}
.row{display:flex;gap:20px}.app,.term{height:400px;border-radius:8px;overflow:hidden}
.app{width:350px;background:#fff;border:1px solid #cfcac0}.app img{width:348px;display:block}
.term{flex:1;background:#1d2327;color:#dfe4e6;padding:16px 18px;
font:13px/1.6 ui-monospace,'DejaVu Sans Mono',monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.g{color:#7fd18b;font-weight:700}.r{color:#ff8f80;font-weight:700}.d{color:#93a0a6}"""


def run(cmd, **env):
    p = subprocess.run([sys.executable, *cmd], cwd=HERE, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **env),
                       capture_output=True, text=True)
    if p.returncode:
        sys.exit(p.stdout + p.stderr)
    return p.stdout


def pytest_line(**env):
    out = run(["-m", "pytest", "test_users.py", "-q", "-p", "no:cacheprovider"], **env)
    return re.search(r"\d+ passed", out).group(0)


def shoot_app(browser, broken):
    page_html = app.PAGE
    if broken:
        app.PAGE = page_html.replace("$('save').onclick = async () => {", "const unused = async () => {")
    server = app.make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page(viewport={"width": 348, "height": 398}, device_scale_factor=2)
    page.goto(f"http://127.0.0.1:{server.server_port}/")
    page.add_style_tag(content="body{font:17px system-ui;margin:24px}label{display:block;margin:10px 0}"
                               "input,button{font:inherit;padding:5px 8px}#quick{display:none}")
    page.get_by_label("Name").fill("Ivan")
    page.get_by_role("button", name="Save", exact=True).click()
    page.wait_for_timeout(400)
    img = base64.b64encode(page.screenshot()).decode()
    page.close()
    server.shutdown()
    app.PAGE = page_html
    return img


def main():
    ok, broken = pytest_line(), pytest_line(BREAK_SAVE="1")
    out = tempfile.mkdtemp()
    run([os.path.join(SKILL, "scripts", "verify.py"), "test_users.py", "--allow-host", "127.0.0.1",
         "--timeout", "2500", "--runs", "3", "--out", out])
    report = open(os.path.join(out, "report.md"), encoding="utf-8").read()
    print(report)
    label = re.search(r"### `.*`: (.+)", report).group(1)
    reasons = re.findall(r"^- (.+)", report.split("## What is wrong")[1].split("\n## ")[0], re.M)
    source = open(os.path.join(HERE, "test_users.py"), encoding="utf-8").read().split("\n\n\n")[1].strip()

    e = html.escape
    code = f"<span class=d>{e(source)}</span>\n\n"
    cmd = "$ pytest test_users.py\n"
    vcmd = "$ python verify.py test_users.py --allow-host 127.0.0.1\n"
    verdict = f"<span class=r>{e(label)}</span>  test_create_user\n\n" + "\n".join(f"- {e(x)}" for x in reasons)
    with sync_playwright() as p:
        b = p.chromium.launch()
        good_app, bad_app = shoot_app(b, False), shoot_app(b, True)
        scenes = [
            ("The app works. The test is green.", good_app, code + cmd, 1300),
            ("The app works. The test is green.", good_app, code + cmd + f"<span class=g>{e(ok)}</span>", 2200),
            ("Now the Save button is broken.", bad_app, code + cmd, 2200),
            ("Save is broken. The test is still green.", bad_app, code + cmd + f"<span class=g>{e(broken)}</span>", 3000),
            ("playwright-test-verifier catches the useless test.", bad_app, vcmd, 1300),
            ("playwright-test-verifier catches the useless test.", bad_app, vcmd + "\n" + verdict, 5500),
        ]
        page = b.new_page(viewport={"width": 960, "height": 520})
        frames = []
        for title, img, term, _ in scenes:
            page.set_content(f"<style>{CSS}</style><h1>{e(title)}</h1><div class=row><div class=app>"
                             f"<img src='data:image/png;base64,{img}'></div><div class=term>{term}</div></div>")
            frames.append(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))
        icon = b.new_page(viewport={"width": 512, "height": 512})
        icon.set_content("<body style='margin:0;background:#1d2327'><svg width=512 height=512 fill=none "
                         "stroke-width=44 stroke-linecap=round stroke-linejoin=round><path stroke='#7fd18b' "
                         "d='M112 268l92 92 196-208'/><path stroke='#ff8f80' d='M328 328l72 72m0-72l-72 72'/></svg>")
        icon.screenshot(path=os.path.join(REPO, ".claude-plugin", "icon.png"))
        b.close()
    frames = [f.quantize(256, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE) for f in frames]
    path = os.path.join(REPO, "assets", "demo.gif")
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=[s[3] for s in scenes], loop=0)
    print(path, os.path.getsize(path) // 1024, "KB")


if __name__ == "__main__":
    main()
