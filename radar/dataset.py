"""data.json: the file read by the public page.

`build` gives exactly the same output as tools/build_data.py in radar-vols-montreal;
`to_docs` does the reverse (data.json -> documents) for shadow mode.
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
    # same order as the database export (one <id>.json file per document, sorted by name)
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
    """data.json -> {deals, hotels, meta} collections, with the ids of the original database."""
    deals = {deal_id(d["origin"], d["dest"], d["depart"]): dict(d) for d in data.get("deals", [])}
    hotels = {hotel_id(h["city"], h["name"], h["checkin"]): dict(h) for h in data.get("hotels", [])}
    return {"deals": deals, "hotels": hotels, "meta": {"status": dict(data.get("meta", {}))}}


def _raw_parts(url: str) -> tuple[str, str, str]:
    """https://raw.githubusercontent.com/OWNER/REPO/BRANCH/PATH -> (OWNER/REPO, BRANCH, PATH)."""
    parts = url.split("raw.githubusercontent.com/", 1)[1].split("?")[0].split("/")
    return f"{parts[0]}/{parts[1]}", parts[2], "/".join(parts[3:])


def fetch_start_reference(day: str, url: str = REFERENCE_DATA_URL, timeout: float = 30,
                          tz: str = "America/Toronto") -> tuple[dict, str]:
    """The data.json production had at the start of `day` (Montreal time).

    Shadow mode must start from the same state as the production run of the same day. If the
    production agent already published today, take the last version committed before midnight.
    Returns (data, where it came from).
    """
    from zoneinfo import ZoneInfo
    current = fetch_reference(url, timeout)
    if str(current.get("meta", {}).get("lastRunAt", ""))[:10] < day:
        return current, "latest version"
    start = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)
    repo, _branch, path = _raw_parts(url)
    r = httpx.get(f"https://api.github.com/repos/{repo}/commits",
                  params={"path": path, "until": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "per_page": 1},
                  timeout=timeout, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    commits = r.json()
    if not commits:
        raise RuntimeError(f"no version of {path} before {day}")
    sha = commits[0]["sha"]
    old = httpx.get(f"https://raw.githubusercontent.com/{repo}/{sha}/{path}", timeout=timeout,
                    follow_redirects=True)
    old.raise_for_status()
    return old.json(), f"version {sha[:7]} (before today's production run)"


def fetch_reference(url: str = REFERENCE_DATA_URL, timeout: float = 30) -> dict:
    """Download the published data.json (?t= skips the raw.githubusercontent.com cache)."""
    import time
    sep = "&" if "?" in url else "?"
    r = httpx.get(f"{url}{sep}t={int(time.time())}", timeout=timeout, follow_redirects=True,
                  headers={"Cache-Control": "no-cache"})
    r.raise_for_status()
    return r.json()
