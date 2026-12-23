import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "skills", "playwright-test-verifier", "selftest"))
import app  # noqa: E402

if os.environ.get("BREAK_SAVE"):  # the bug: the Save button no longer does anything
    assert "$('save').onclick = async () => {" in app.PAGE
    app.PAGE = app.PAGE.replace("$('save').onclick = async () => {", "const unused = async () => {")


@pytest.fixture(scope="session")
def app_url():
    server = app.make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
