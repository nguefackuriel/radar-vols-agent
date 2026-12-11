"""Chromium driven by Playwright (shown on a virtual Xvfb screen).

The page runs exactly the same JavaScript extractors as the original agent.
Google Flights Explorer does not load its map in a hidden tab or without a screen,
so the browser is shown by default (BROWSER_HEADLESS=0), inside xvfb-run.
"""
from __future__ import annotations

import logging
import os
import random
import time
from functools import lru_cache
from importlib import resources

log = logging.getLogger("radar.browser")


@lru_cache(maxsize=None)
def load_js(name: str) -> str:
    return resources.files("radar").joinpath(f"js/{name}.js").read_text(encoding="utf-8")


def wrap(script: str) -> str:
    """The scripts end with OUT (the returned value): wrap them in an async function."""
    body = script.rstrip().rstrip(";")
    if body.endswith("OUT"):
        body = body[:-3].rstrip().rstrip(";")
    return f"(async () => {{ {body}; return OUT; }})()"


class Browser:
    def __init__(self, settings):
        self.s = settings
        self._pw = self._ctx = self.page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        kw = dict(
            user_data_dir=str(self.s.profile_dir), headless=self.s.headless, locale="fr-CA",
            timezone_id="America/Toronto", viewport={"width": 1440, "height": 1000},
            extra_http_headers={"Accept-Language": "fr-CA,fr;q=0.9,en;q=0.6"},
            # --disable-dev-shm-usage: /dev/shm is often tiny in containers (Jupyter, Docker)
            args=["--lang=fr-CA", "--disable-blink-features=AutomationControlled", "--no-first-run",
                  "--disable-dev-shm-usage", "--disable-crash-reporter"],
            env=self._env(),
        )
        if self.s.proxy:
            kw["proxy"] = {"server": self.s.proxy}
        if self.s.chromium_path:
            kw["executable_path"] = self.s.chromium_path
        self.s.profile_dir.mkdir(parents=True, exist_ok=True)
        self._ctx = self._pw.chromium.launch_persistent_context(**kw)
        self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self.page.set_default_timeout(60_000)
        return self

    def _env(self) -> dict:
        """Chrome writes crash reports and caches under ~/.config and ~/.cache, whatever the profile.
        On some lab servers these folders belong to another account and Chrome stops at once
        ("chrome_crashpad_handler: --database is required", SIGTRAP). So Chrome gets its own
        writable folders inside the data folder."""
        base = self.s.data_dir / "chrome-home"
        env = dict(os.environ)
        for key, sub in (("HOME", ""), ("XDG_CONFIG_HOME", ".config"), ("XDG_CACHE_HOME", ".cache"),
                         ("XDG_DATA_HOME", ".local/share")):
            path = (base / sub).resolve()
            path.mkdir(parents=True, exist_ok=True)
            env[key] = str(path)
        return env

    def __exit__(self, *exc):
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    # ------------------------------------------------------------
    def goto(self, url: str) -> int | None:
        """Open the page; return the HTTP status (None if unknown)."""
        for attempt in range(2):
            try:
                resp = self.page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                self._consent()
                return resp.status if resp is not None else None
            except Exception as e:  # timeout, network
                log.warning("navigation failed (%s): %s", attempt + 1, str(e).splitlines()[0][:200])
                time.sleep(3)
        raise RuntimeError(f"page not reachable: {url[:90]}")

    def _consent(self) -> None:
        """Google consent page (rare in Canada): pick the most private option."""
        if "consent.google" not in self.page.url:
            return
        for label in ("Tout refuser", "Reject all"):
            btn = self.page.get_by_role("button", name=label)
            if btn.count():
                btn.first.click()
                self.page.wait_for_load_state("domcontentloaded")
                return

    def run(self, url: str, script: str, settle_ms: int = 0) -> str:
        """Open the URL, then run one of the radar/js scripts (by name)."""
        self.goto(url)
        if settle_ms:
            self.page.wait_for_timeout(settle_ms)
        out = self.page.evaluate(wrap(load_js(script)))
        time.sleep(self.s.pause_s + random.random())
        return str(out or "")

    def eval(self, script: str) -> str:
        """Run one of the radar/js scripts on the page that is already open."""
        return str(self.page.evaluate(wrap(load_js(script))) or "")

    def save_debug(self, name: str) -> str:
        """Save the text and a screenshot of the open page to data/debug/ (to see what Google shows)."""
        d = self.s.data_dir / "debug"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.txt").write_text(f"{self.page.url}\n\n{self.page.evaluate('document.body.innerText')}",
                                       encoding="utf-8")
        self.page.screenshot(path=str(d / f"{name}.png"), full_page=True)
        return str(d / f"{name}.txt")

    def text(self, url: str, limit: int = 60_000) -> str:
        """Visible text of a page (fallback for deal sites that refuse plain requests)."""
        self.goto(url)
        self.page.wait_for_timeout(2500)
        return (self.page.evaluate("document.body.innerText") or "")[:limit]

    def main_text(self, limit: int = 40_000) -> str:
        return (self.page.evaluate("(document.querySelector('main')||document.body).innerText") or "")[:limit]

    @property
    def title(self) -> str:
        return self.page.title()
