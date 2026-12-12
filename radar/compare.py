"""Shadow mode: compare the result of the open source agent with the production agent.

Both agents start from the same state (data.json published the day before) and run at the same time.
A deal is "new" if it did not exist at the start (or not with this discovery date).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .util import norm


def _fkey(d):
    return (d["origin"], d["dest"], d["depart"], d["ret"])


def _hkey(h):
    return (norm(h["name"]), h["checkin"])


def new_items(start: dict, result: dict, kind: str) -> dict:
    key = _fkey if kind == "deals" else _hkey
    before = {key(x): x for x in start.get(kind, [])}
    out = {}
    for x in result.get(kind, []):
        k = key(x)
        if x.get("status") == "active" and (k not in before or before[k].get("foundAt") != x.get("foundAt")):
            out[k] = x
    return out


def expired_from_start(start: dict, result: dict, kind: str) -> set:
    key = _fkey if kind == "deals" else _hkey
    was = {key(x) for x in start.get(kind, []) if x.get("status") == "active"}
    now = {key(x): x.get("status") for x in result.get(kind, [])}
    return {k for k in was if now.get(k, "expired") == "expired"}


def jaccard(a: set, b: set) -> float:
    return round(len(a & b) / len(a | b), 3) if a | b else 1.0


def compare(start: dict, prod: dict, oss: dict, day: str, oss_run: dict | None = None) -> dict:
    cf, of = new_items(start, prod, "deals"), new_items(start, oss, "deals")
    ch, oh = new_items(start, prod, "hotels"), new_items(start, oss, "hotels")
    c_routes, o_routes = {k[:2] for k in cf}, {k[:2] for k in of}
    c_dests, o_dests = {k[1] for k in cf}, {k[1] for k in of}
    c_names, o_names = {k[0] for k in ch}, {k[0] for k in oh}
    ce_f, oe_f = expired_from_start(start, prod, "deals"), expired_from_start(start, oss, "deals")
    ce_h, oe_h = expired_from_start(start, prod, "hotels"), expired_from_start(start, oss, "hotels")
    was_f = {_fkey(x) for x in start.get("deals", []) if x.get("status") == "active"}
    was_h = {_hkey(x) for x in start.get("hotels", []) if x.get("status") == "active"}
    same_price = []
    for k in set(cf) & set(of):
        same_price.append(abs(cf[k]["price"] - of[k]["price"]))
    cm, om = prod.get("meta", {}), oss.get("meta", {})
    r = {
        "date": day,
        "prod_run": cm.get("lastRunAt", ""), "oss_run": om.get("lastRunAt", ""),
        "flights_new_prod": len(cf), "flights_new_oss": len(of),
        "flights_exact": len(set(cf) & set(of)), "flights_route": len(c_routes & o_routes),
        "flights_route_jaccard": jaccard(c_routes, o_routes), "flights_dest_jaccard": jaccard(c_dests, o_dests),
        "hotels_new_prod": len(ch), "hotels_new_oss": len(oh),
        "hotels_exact": len(set(ch) & set(oh)), "hotels_name": len(c_names & o_names),
        "hotels_name_jaccard": jaccard(c_names, o_names),
        "expire_agree_flights": round(1 - len(ce_f ^ oe_f) / len(was_f), 3) if was_f else 1.0,
        "expire_agree_hotels": round(1 - len(ce_h ^ oe_h) / len(was_h), 3) if was_h else 1.0,
        "price_gap_avg": round(sum(same_price) / len(same_price), 1) if same_price else "",
        "routes_scanned_prod": cm.get("routesScanned", ""), "routes_scanned_oss": om.get("routesScanned", ""),
        "hotels_scanned_prod": cm.get("hotelsScanned", ""), "hotels_scanned_oss": om.get("hotelsScanned", ""),
        "active_flights_prod": cm.get("dealsActive", ""), "active_flights_oss": om.get("dealsActive", ""),
        "active_hotels_prod": cm.get("hotelsActive", ""), "active_hotels_oss": om.get("hotelsActive", ""),
        "llm_calls": (oss_run or {}).get("llm", {}).get("calls", ""),
        "llm_tokens": ((oss_run or {}).get("llm", {}).get("prompt_tokens", 0) +
                       (oss_run or {}).get("llm", {}).get("completion_tokens", 0)) if oss_run else "",
        "oss_minutes": (oss_run or {}).get("minutes", ""),
    }
    r["_detail"] = {
        "flights_prod_only": sorted(set(cf) - set(of)), "flights_oss_only": sorted(set(of) - set(cf)),
        "flights_both": sorted(set(cf) & set(of)),
        "hotels_prod_only": sorted(set(ch) - set(oh)), "hotels_oss_only": sorted(set(oh) - set(ch)),
        "cf": cf, "of": of, "ch": ch, "oh": oh,
        "expired_prod_only": sorted(ce_f - oe_f), "expired_oss_only": sorted(oe_f - ce_f),
    }
    return r


def _fl(d: dict) -> str:
    return f"{d['origin']} to {d['dest']} ({d['destCity']}) {d['depart']}/{d['ret']}: {d['price']} $ (-{d['pct']} %)"


def _ho(h: dict) -> str:
    return f"{h['name']}, {h['city']} {h['checkin']}: {h['price']} $ (-{h['pct']} %)"


def why_missed(r: dict, routes: dict) -> list[str]:
    """For the flights only production found: what the open source agent did with that route."""
    d, out = r["_detail"], []
    for k in d["flights_prod_only"]:
        x = d["cf"][k]
        info = routes.get(f"{x['origin']}-{x['dest']}")
        if info is None:                                  # on a page, but the city had no airport
            info = next((v for k, v in routes.items() if k.startswith(f"{x['origin']}-?")
                         and v.get("city", "").lower() == str(x.get("destCity", "")).lower()), None)
        if info is None:
            why = "the route was not on any Explorer page read by the open source agent"
            if x.get("source") and x["source"] != "Explorer":
                why = f"lead from {x['source']}, not read by the open source agent"
        else:
            why = info.get("status", "?")
            if info.get("dates") and info["dates"][0] != x["depart"]:
                why += f"; Explorer showed other dates ({info['dates'][0]}/{info['dates'][1]})"
        out.append(f"{x['origin']} to {x['dest']} ({x['destCity']}): {why}")
    return out


def markdown(r: dict, recheck: dict | None = None, routes: dict | None = None) -> str:
    d = r["_detail"]
    gap = "n/a" if r["price_gap_avg"] == "" else f"{r['price_gap_avg']} $"
    L = [f"# Shadow mode report, {r['date']}", "",
         f"Production agent run: {r['prod_run']}. Open source agent run: {r['oss_run']}.", "",
         "| | Production | Open source | Shared |", "|---|---:|---:|---:|",
         f"| New flights | {r['flights_new_prod']} | {r['flights_new_oss']} | {r['flights_exact']} same deal, "
         f"{r['flights_route']} same route |",
         f"| New hotels | {r['hotels_new_prod']} | {r['hotels_new_oss']} | {r['hotels_exact']} same deal, "
         f"{r['hotels_name']} same hotel |",
         f"| Routes scanned | {r['routes_scanned_prod']} | {r['routes_scanned_oss']} | |",
         f"| Hotel offers scanned | {r['hotels_scanned_prod']} | {r['hotels_scanned_oss']} | |",
         f"| Active flights | {r['active_flights_prod']} | {r['active_flights_oss']} | |",
         f"| Active hotels | {r['active_hotels_prod']} | {r['active_hotels_oss']} | |", "",
         f"- Route overlap (Jaccard): **{r['flights_route_jaccard']}**; destinations: "
         f"{r['flights_dest_jaccard']}; hotels: **{r['hotels_name_jaccard']}**",
         f"- Agreement on expired deals: flights {r['expire_agree_flights']}, hotels {r['expire_agree_hotels']}",
         f"- Average price gap on identical flights: {gap}",
         f"- Local model: {r['llm_calls']} calls, {r['llm_tokens']} tokens, run time {r['oss_minutes']} min "
         "(0 $ in tokens)", ""]
    for title, keys, src, fmt in [
        ("Flights found by both", d["flights_both"], d["of"], _fl),
        ("Flights found only in production", d["flights_prod_only"], d["cf"], _fl),
        ("Flights found only by the open source agent", d["flights_oss_only"], d["of"], _fl),
        ("Hotels found only in production", d["hotels_prod_only"], d["ch"], _ho),
        ("Hotels found only by the open source agent", d["hotels_oss_only"], d["oh"], _ho)]:
        if keys:
            L += [f"## {title} ({len(keys)})", ""] + [f"- {fmt(src[k])}" for k in keys[:25]] + [""]
    if routes is not None and d["flights_prod_only"]:
        L += ["## Why the open source agent missed them", ""] + [f"- {x}" for x in why_missed(r, routes)] + [""]
    if recheck:
        L += ["## Second check of the differences", "",
              "Each deal found by only one agent is checked again right away by the open source checker:", ""]
        L += [f"- {line}" for line in recheck.get("lines", [])] + [""]
        L.append(f"Confirmed now: {recheck.get('confirmed', 0)} of {recheck.get('checked', 0)}.")
    return "\n".join(L) + "\n"


def append_history(path: Path, r: dict) -> None:
    row = {k: v for k, v in r.items() if not k.startswith("_")}
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    if not new:
        with path.open(encoding="utf-8") as f:
            rows = [x for x in csv.DictReader(f) if x.get("date") != r["date"]]
    rows.append(row)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        w.writeheader()
        for x in rows:
            w.writerow({k: x.get(k, "") for k in row.keys()})


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
