"""Probe the isolated Compose example with its packaged Python and Chromium."""

import os
import sys
import time

from playwright.sync_api import sync_playwright

from billcollector import config, display, recipes
from billcollector.db import Database
from billcollector.runner import _start_display_stack
from billcollector.ui.auth import get_password_hash
from vault_transport import vault_http_request

RECIPE = """\
services:
- serviceName: Compose smoke
  steps:
  - step: 1
    description: Open synthetic page
    methods:
    - method: goto
      arguments:
      - url: http://proxy/
"""


def check_proxy():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(chromium_sandbox=True)
        try:
            anonymous = browser.new_context(ignore_https_errors=True)
            for path in ("/", "/browser/vnc.html", "/browser/websockify"):
                assert anonymous.request.get(f"https://proxy{path}").status == 401
            context = browser.new_context(
                ignore_https_errors=True,
                http_credentials={"username": "smoke", "password": "compose-smoke"},
            )
            page = context.new_page()
            assert page.goto("https://proxy/login").ok
            assert "BillCollector" in page.title()
            for _ in range(30):
                response = context.request.get("https://proxy/browser/vnc.html")
                if response.ok:
                    break
                assert response.status == 502
                time.sleep(0.2)
            else:
                raise RuntimeError("noVNC did not start")
            assert page.evaluate("""() => new Promise((resolve, reject) => {
                const socket = new WebSocket('wss://proxy/browser/websockify', 'binary');
                socket.binaryType = 'arraybuffer';
                const timeout = setTimeout(() => { socket.close(); reject('RFB timeout'); }, 5000);
                socket.onmessage = event => {
                    clearTimeout(timeout);
                    resolve(new TextDecoder().decode(event.data));
                    socket.close();
                };
                socket.onerror = () => { clearTimeout(timeout); reject('RFB connection failed'); };
            })""").startswith("RFB ")
        finally:
            browser.close()


def main():
    assert (os.getuid(), os.getgid()) == (1003, 1000)
    config.load_env()
    db = Database()
    try:
        assert db.list_tasks() == []
        assert get_password_hash(db)
        saved = config.recipe_save_path_for("Compose smoke")
        if sys.argv[1:] == ["recreated"]:
            assert db.get_setting("display_count") == "1"
            assert db.get_setting("vnc_password") == "smokepw"
            assert saved.read_text() == RECIPE
            assert recipes.load_recipe(saved)[0]
            print("PASS recreated container: zero tasks, persisted settings, password hash and recipe")
            return

        assert not list(config.RECIPE_EXTRA_DIR.iterdir())
        assert config.RECIPE_SCHEMA.is_file()
        assert recipes.save_recipe(saved, RECIPE) == (True, None)
        invalid = RECIPE.replace("step: 1", "step: wrong-type")
        ok, error = recipes.save_recipe(saved, invalid)
        assert not ok and "must satisfy type integer" in error
        db.set_setting("max_concurrency", "1")
        db.set_setting("display_count", "1")
        db.set_setting("vnc_password", "smokepw")
        response = vault_http_request("GET", os.environ["BW_API_URL"] + "/status", None, 5)
        assert response.status_code == 200 and response.text == "synthetic vault status"
        print("PASS UID 1003:1000, zero tasks, empty overlay validation, vault Host", flush=True)

        number, port = display.allocate_display(db)
        assert port == 6080
        try:
            children = _start_display_stack(db, 1, number)
            try:
                check_proxy()
                print("PASS Chromium sandbox, authenticated HTTPS UI and noVNC, RFB over WebSocket")
            finally:
                display.stop_display_stack(children)
        finally:
            display.release_display(number)
    finally:
        db.close()


if __name__ == "__main__":
    main()
