"""data.json : le fichier lu par la page publique.

`build` reproduit exactement tools/build_data.py du dépôt radar-vols-montreal ;
`load_reference` fait l'inverse (data.json -> documents) pour le mode ombre.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx

from .config import KEEP_EXPIRED_DAYS, REFERENCE_DATA_URL
from .util import deal_id, hotel_id

FLIGHT = ("origin originCity dest destCity country region price usual saving pct airline stops "
          "duration depart ret url status foundAt lastSeenAt note source").split()
HOTEL = ("name city locality province provinceCode address stars rating reviews price usual saving pct "
         "checkin checkout nights url status foundAt lastSeenAt source note").split()


def build(deals: dict[str, dict], hotels: dict[str, dict], meta: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    cut = (now - timedelta(days=KEEP_EXPIRED_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    recent = lambda x: x.get("status") != "expired" or str(x.get("lastSeenAt") or x.get("foundAt") or "") >= cut
    # même ordre que l'export de la base (un fichier <id>.json par document, triés par nom)
    ds = [deals[i] for i in sorted(deals, key=lambda i: i + ".json")]
    ds = [{k: d[k] for k in FLIGHT if k in d} for d in ds if d.get("origin") and d.get("dest")]
    hs = [hotels[i] for i in sorted(hotels, key=lambda i: i + ".json")]
    hs = [{k: h[k] for k in HOTEL if k in h} for h in hs if h.get("name") and h.get("city")]
    ds = [d for d in ds if recent(d)]
    hs = [h for h in hs if recent(h)]
    meta = dict(sorted(meta.items()))
    meta["dealsActive"] = sum(1 for d in ds if d.get("status") != "expired")
    meta["hotelsActive"] = sum(1 for h in hs if h.get("status") == "active")
    return {"meta": meta, "deals": ds, "hotels": hs}


def dumps(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def to_docs(data: dict) -> dict[str, dict[str, dict]]:
    """data.json -> collections {deals, hotels, meta} avec les identifiants de la base d'origine."""
    deals = {deal_id(d["origin"], d["dest"], d["depart"]): dict(d) for d in data.get("deals", [])}
    hotels = {hotel_id(h["city"], h["name"], h["checkin"]): dict(h) for h in data.get("hotels", [])}
    return {"deals": deals, "hotels": hotels, "meta": {"status": dict(data.get("meta", {}))}}


def fetch_reference(url: str = REFERENCE_DATA_URL, timeout: float = 30) -> dict:
    """Télécharge le data.json publié (paramètre ?t= pour contourner le cache de raw.githubusercontent.com)."""
    import time
    sep = "&" if "?" in url else "?"
    r = httpx.get(f"{url}{sep}t={int(time.time())}", timeout=timeout, follow_redirects=True,
                  headers={"Cache-Control": "no-cache"})
    r.raise_for_status()
    return r.json()
