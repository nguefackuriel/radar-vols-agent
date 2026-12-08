"""Mode ombre : compare le résultat de l'agent open source à celui de l'agent en production.

Les deux agents partent du même état (data.json publié la veille) et tournent à la même heure.
Une aubaine est « nouvelle » si elle n'existait pas (ou pas avec cette date de découverte) au départ.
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
    return f"{d['origin']}→{d['dest']} ({d['destCity']}) {d['depart']}/{d['ret']} : {d['price']} $ (−{d['pct']} %)"


def _ho(h: dict) -> str:
    return f"{h['name']} — {h['city']} {h['checkin']} : {h['price']} $ (−{h['pct']} %)"


def markdown(r: dict, recheck: dict | None = None) -> str:
    d = r["_detail"]
    L = [f"# Mode ombre — {r['date']}", "",
         f"Agent en production : exécution {r['prod_run']} · agent open source : exécution {r['oss_run']}", "",
         "| | Production | Open source | En commun |", "|---|---:|---:|---:|",
         f"| Nouveaux vols | {r['flights_new_prod']} | {r['flights_new_oss']} | {r['flights_exact']} identiques, "
         f"{r['flights_route']} même route |",
         f"| Nouveaux hôtels | {r['hotels_new_prod']} | {r['hotels_new_oss']} | {r['hotels_exact']} identiques, "
         f"{r['hotels_name']} même hôtel |",
         f"| Routes balayées | {r['routes_scanned_prod']} | {r['routes_scanned_oss']} | |",
         f"| Hôtels en offre balayés | {r['hotels_scanned_prod']} | {r['hotels_scanned_oss']} | |",
         f"| Vols actifs | {r['active_flights_prod']} | {r['active_flights_oss']} | |",
         f"| Hôtels actifs | {r['active_hotels_prod']} | {r['active_hotels_oss']} | |", "",
         f"- Recouvrement des routes (Jaccard) : **{r['flights_route_jaccard']}** ; des destinations : "
         f"{r['flights_dest_jaccard']} ; des hôtels : **{r['hotels_name_jaccard']}**",
         f"- Accord sur les expirations : vols {r['expire_agree_flights']}, hôtels {r['expire_agree_hotels']}",
         f"- Écart moyen de prix sur les vols identiques : "
         f"{'n/a' if r['price_gap_avg'] == '' else str(r['price_gap_avg']) + ' $'}",
         f"- Modèle local : {r['llm_calls']} appels, {r['llm_tokens']} jetons, exécution de {r['oss_minutes']} min "
         "(0 $ de jetons)", ""]
    for title, keys, src, fmt in [
        ("Vols trouvés par les deux", d["flights_both"], d["of"], _fl),
        ("Vols seulement en production", d["flights_prod_only"], d["cf"], _fl),
        ("Vols seulement en open source", d["flights_oss_only"], d["of"], _fl),
        ("Hôtels seulement en production", d["hotels_prod_only"], d["ch"], _ho),
        ("Hôtels seulement en open source", d["hotels_oss_only"], d["oh"], _ho)]:
        if keys:
            L += [f"## {title} ({len(keys)})", ""] + [f"- {fmt(src[k])}" for k in keys[:25]] + [""]
    if recheck:
        L += ["## Contre-vérification des écarts", "",
              "Chaque aubaine trouvée par un seul agent est revérifiée tout de suite par le vérificateur open source :", ""]
        L += [f"- {line}" for line in recheck.get("lines", [])] + [""]
        L.append(f"Confirmées maintenant : {recheck.get('confirmed', 0)} sur {recheck.get('checked', 0)}.")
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
