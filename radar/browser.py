"""Navigateur Chromium piloté par Playwright (affiché dans un écran virtuel Xvfb).

On exécute dans la page exactement les mêmes scripts JavaScript que l'agent d'origine.
Google Flights Explorer ne charge pas sa carte dans un onglet caché ou sans affichage :
d'où le mode « affiché » par défaut (BROWSER_HEADLESS=0) sous xvfb-run dans le conteneur.
"""
from __future__ import annotations

import logging
import random
import time
from functools import lru_cache
from importlib import resources

log = logging.getLogger("radar.browser")


@lru_cache(maxsize=None)
def load_js(name: str) -> str:
    return resources.files("radar").joinpath(f"js/{name}.js").read_text(encoding="utf-8")


def wrap(script: str) -> str:
    """Les scripts finissent par « OUT » (valeur renvoyée) : on les place dans une fonction async."""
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
            # --disable-dev-shm-usage : /dev/shm est souvent minuscule dans les conteneurs (Jupyter, Docker)
            args=["--lang=fr-CA", "--disable-blink-features=AutomationControlled", "--no-first-run",
                  "--disable-dev-shm-usage"],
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

    def __exit__(self, *exc):
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    # ------------------------------------------------------------
    def goto(self, url: str) -> None:
        for attempt in range(2):
            try:
                self.page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                self._consent()
                return
            except Exception as e:  # délai dépassé, réseau
                log.warning("navigation échouée (%s) : %s", attempt + 1, e)
                time.sleep(3)
        raise RuntimeError(f"page injoignable : {url[:90]}")

    def _consent(self) -> None:
        """Page de consentement Google (rare au Canada) : on choisit l'option la plus protectrice."""
        if "consent.google" not in self.page.url:
            return
        for label in ("Tout refuser", "Reject all"):
            btn = self.page.get_by_role("button", name=label)
            if btn.count():
                btn.first.click()
                self.page.wait_for_load_state("domcontentloaded")
                return

    def run(self, url: str, script: str, settle_ms: int = 0) -> str:
        """Ouvre l'URL puis exécute un des scripts de radar/js (par son nom)."""
        self.goto(url)
        if settle_ms:
            self.page.wait_for_timeout(settle_ms)
        out = self.page.evaluate(wrap(load_js(script)))
        time.sleep(self.s.pause_s + random.random())
        return str(out or "")

    def text(self, url: str, limit: int = 60_000) -> str:
        """Texte visible d'une page (repli pour les sites d'aubaines qui refusent les requêtes simples)."""
        self.goto(url)
        self.page.wait_for_timeout(2500)
        return (self.page.evaluate("document.body.innerText") or "")[:limit]

    def main_text(self, limit: int = 40_000) -> str:
        return (self.page.evaluate("(document.querySelector('main')||document.body).innerText") or "")[:limit]

    @property
    def title(self) -> str:
        return self.page.title()
