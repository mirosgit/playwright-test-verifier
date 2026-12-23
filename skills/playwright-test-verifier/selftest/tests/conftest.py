import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import make_server  # noqa: E402


@pytest.fixture(scope="session")
def app_url():
    server = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


try:
    import pytest_playwright  # noqa: F401  (the page fixture comes from the plugin)
except ImportError:
    from playwright.sync_api import sync_playwright

    @pytest.fixture(scope="session")
    def _browser():
        with sync_playwright() as p:
            b = p.chromium.launch()
            yield b
            b.close()

    @pytest.fixture
    def page(_browser):
        ctx = _browser.new_context()
        yield ctx.new_page()
        ctx.close()
