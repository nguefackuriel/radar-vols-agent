import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from radar.util import MONTH_ABBR, DAY_ABBR, MONTHS, norm

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 8, 13, 24, tzinfo=timezone.utc)


def fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


@pytest.fixture
def reference():
    return json.loads(fixture("reference_2026-12-08.json"))


class FakeBrowser:
    """Rejoue les sorties réelles des scripts, adaptées à l'URL demandée."""

    def __init__(self, trend=True):
        self.calls = []
        self.trend = trend

    def run(self, url, script, settle_ms=0):
        self.calls.append((script, url))
        if script == "explore":
            if "Europe" in url and "YUL" in url:
                return fixture("explore_yul_europe.txt")
            return "Montréal vers Toutes destinations | Explorer | 0 destinations\n"
        if script == "flight_check":
            import base64
            from radar.config import ORIGIN_CITY
            tfs = parse_qs(urlparse(url).query)["tfs"][0]
            codes = re.findall(rb"[A-Z]{3}", base64.urlsafe_b64decode(tfs + "=" * (-len(tfs) % 4)))
            out = fixture("flight_check_btv_aus.txt").replace("Burlington vers Austin",
                                                              f"{ORIGIN_CITY[codes[0].decode()]} vers {codes[1].decode()}")
            return out if self.trend else out.replace("Le prix des vols est actuellement bas : ils coûtent 104 $CA "
                                                      "de moins que le prix habituel pour votre recherche", "")
        q = unquote(parse_qs(urlparse(url).query).get("q", [""])[0])
        m = re.search(r"hôtels à (.+) du (\d+) (\S+) au (\d+) (\S+) (\d{4})", q)
        shown = ""
        if m:
            city, d1, m1, d2, m2, y = m.groups()
            shown = f"ven. {d1} {MONTH_ABBR[MONTHS[norm(m1)]]} → dim. {d2} {MONTH_ABBR[MONTHS[norm(m2)]]}"
        scan = fixture("hotel_scan_banff.txt").split("\n")
        if script == "hotel_scan":
            head = f"Trouvez un hébergement à {city} | {shown} | filtre offres=oui | offres=11 | lues=18"
            from urllib.parse import quote
            rows = [";".join(l.replace("Banff", city).split(";")[:6] +
                             [f"https://www.google.com/travel/search?q={quote(q)}&curr=CAD&hl=fr&gl=CA&fx={i}"])
                    for i, l in enumerate(scan[1:])]
            return head + "\n" + "\n".join(rows)
        if script == "hotel_check":
            out = fixture("hotel_check_banff.txt").split(" ## ")
            fx = parse_qs(urlparse(url).query).get("fx")
            if fx and m:
                name, price, pct = scan[1 + int(fx[0])].split(";")[:3]
                out[0], out[2], out[3], out[8] = name.replace("Banff", city), price, pct, shown
            return " ## ".join(out)
        raise AssertionError(script)

    def main_text(self, limit=0):
        return ""


class FakeLLM:
    """Modèle factice : répond aux demandes de géographie à partir d'une table."""

    TABLE = {"Paris": "CDG", "Lisbonne": "LIS", "Athènes": "ATH", "Archipel de Santorin": "JTR",
             "Reykjavík": "KEF", "Cracovie": "KRK", "Valence": "VLC", "Cancún": "CUN"}

    def __init__(self):
        self.calls = 0

    def json(self, messages, schema, purpose, **kw):
        self.calls += 1
        text = messages[-1]["content"]
        names = re.findall(r"^- (.+?)(?: \(page .*\))?$", text, re.M)
        return schema.model_validate({"items": [{"name": n, "iata": self.TABLE.get(n, "XXX")} for n in names]})

    def run_tools(self, *a, **k):
        return []

    def ready(self):
        return True
