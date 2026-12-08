"""Étape 4 : mise à jour de la base (création, revérification, expiration, variété, plafonds)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import config as C
from .flights import FlightResult
from .hotels import HotelResult
from .util import deal_id, hotel_id, iso, parse_iso, stops_label


@dataclass
class Changes:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)
    to_check: list[dict] = field(default_factory=list)   # « À vérifier » (signaux sans tendance)

    def expire(self, docs: dict, i: str) -> None:
        if docs[i].get("status") != "expired":
            docs[i]["status"] = "expired"
            if i in self.created:
                self.created.remove(i)
            else:
                self.expired.append(i)


def flight_note(origin: str, airline: str) -> str:
    notes = []
    if any(x.lower() in (airline or "").lower() for x in C.LOW_COST_BAGS):
        notes.append(C.BAGS_NOTE)
    if origin in C.ORIGIN_NOTE:
        notes.append(C.ORIGIN_NOTE[origin])
    return " ".join(notes)


def _recent_key(d: dict) -> str:
    return max(d.get("lastSeenAt") or "", d.get("foundAt") or "")


def _keep_best(docs: dict, ids: list[str], keep: int, ch: Changes, tie=_recent_key) -> None:
    ranked = sorted(ids, key=lambda i: (docs[i].get("pct") or 0, tie(docs[i])), reverse=True)
    for i in ranked[keep:]:
        ch.expire(docs, i)


# ================================================================ VOLS

def apply_flights(deals: dict[str, dict], results: list[FlightResult], now: datetime, today: date) -> Changes:
    ch = Changes()
    ts = iso(now)
    for r in results:
        c, nums = r.cand, r.numbers
        ok = nums is not None and nums[3] >= C.FLIGHT_MIN_PCT
        if c.kind == "A":
            if c.doc_id not in deals or r.error:
                continue                      # incident technique (page non chargée) : on ne conclut rien
            if ok:
                price, usual, saving, pct = nums
                deals[c.doc_id].update(price=price, usual=usual, saving=saving, pct=pct, lastSeenAt=ts)
                ch.updated.append(c.doc_id)
            else:
                ch.expire(deals, c.doc_id)
            continue
        if not ok:
            fc = r.check
            if (c.source != "Explorer" and fc is not None and fc.price and not fc.trend
                    and c.seen_price and fc.price <= c.seen_price * (1 + C.SIGNAL_TOLERANCE)):
                ch.to_check.append({"origin": c.origin, "dest": c.dest, "destCity": c.dest_city,
                                    "depart": c.depart, "ret": c.ret, "price": fc.price,
                                    "announced": c.seen_price, "source": c.source, "url": c.url})
            continue
        price, usual, saving, pct = nums
        fc = r.check
        stops = fc.stops if fc.stops is not None else None
        stops_txt = stops_label(stops) if stops is not None else (
            "Direct" if "sans escale" in (c.stops or "").lower() else (c.stops or ""))
        i = deal_id(c.origin, c.dest, c.depart)
        deals[i] = {
            "origin": c.origin, "originCity": C.ORIGIN_CITY[c.origin], "dest": c.dest, "destCity": c.dest_city,
            "country": c.country, "region": c.region, "price": price, "usual": usual, "saving": saving,
            "pct": pct, "airline": fc.airline, "stops": stops_txt, "duration": fc.duration or c.duration,
            "depart": c.depart, "ret": c.ret, "url": c.url, "status": "active", "foundAt": ts,
            "lastSeenAt": ts, "source": c.source, "note": flight_note(c.origin, fc.airline),
        }
        if i not in ch.created:
            ch.created.append(i)
    sweep_flights(deals, now, today, ch)
    return ch


def sweep_flights(deals: dict[str, dict], now: datetime, today: date, ch: Changes) -> None:
    lead = (today + timedelta(days=C.FLIGHT_EXPIRE_LEAD_DAYS)).isoformat()
    unseen = now - timedelta(days=C.FLIGHT_EXPIRE_UNSEEN_DAYS)
    for i, d in deals.items():
        if d.get("status") != "active":
            continue
        seen = parse_iso(d.get("lastSeenAt") or d.get("foundAt") or "")
        if d["depart"] < lead or seen is None or seen < unseen:
            ch.expire(deals, i)
    active = lambda: [i for i, d in deals.items() if d.get("status") == "active"]
    groups = defaultdict(list)
    for i in active():
        groups[(deals[i]["origin"], deals[i]["dest"])].append(i)
    for ids in groups.values():
        _keep_best(deals, ids, C.MAX_ACTIVE_PER_ROUTE, ch)
    groups = defaultdict(list)
    for i in active():
        groups[deals[i]["dest"]].append(i)
    for ids in groups.values():
        _keep_best(deals, ids, C.MAX_ACTIVE_PER_DEST, ch)
    _keep_best(deals, active(), C.MAX_ACTIVE_FLIGHTS, ch)


# ================================================================ HÔTELS

def apply_hotels(hotels: dict[str, dict], results: list[HotelResult], now: datetime, today: date) -> Changes:
    ch = Changes()
    ts = iso(now)
    for r in results:
        c = r.cand
        if c.kind == "A":
            if c.doc_id not in hotels or r.reason == "fiche non chargée":
                continue
            if r.confirmed:
                hotels[c.doc_id].update(price=r.price, usual=r.usual, saving=r.saving, pct=r.pct, lastSeenAt=ts)
                ch.updated.append(c.doc_id)
            else:
                ch.expire(hotels, c.doc_id)
            continue
        if not r.confirmed:
            continue
        hc = r.check
        code = hc.province_code
        locality = hc.locality or c.city
        i = hotel_id(c.city, c.name, c.checkin)
        doc = {
            "name": c.name, "city": c.city, "locality": locality, "province": C.PROVINCES.get(code, ""),
            "provinceCode": code, "address": hc.address, "rating": r.rating, "reviews": r.reviews,
            "price": r.price, "usual": r.usual, "saving": r.saving, "pct": r.pct, "checkin": c.checkin,
            "checkout": c.checkout, "nights": 2, "url": hc.url or c.url, "status": "active", "foundAt": ts,
            "lastSeenAt": ts, "source": "Google Hotels",
            "note": f"Situé à {locality}, près de {c.city}." if locality and locality != c.city else "",
        }
        stars = hc.stars or _stars(c.category)
        if stars:
            doc["stars"] = stars
        hotels[i] = doc
        if i not in ch.created:
            ch.created.append(i)
    sweep_hotels(hotels, now, today, ch)
    return ch


def _stars(category: str) -> int | None:
    from .parsers import STARS
    for k, v in STARS.items():
        if f"hôtel {k} étoile" in (category or ""):
            return v
    return None


def sweep_hotels(hotels: dict[str, dict], now: datetime, today: date, ch: Changes) -> None:
    lead = (today + timedelta(days=C.HOTEL_MIN_LEAD_DAYS)).isoformat()
    unseen = now - timedelta(days=C.HOTEL_EXPIRE_UNSEEN_DAYS)
    for i, h in hotels.items():
        if h.get("status") != "active":
            continue
        seen = parse_iso(h.get("lastSeenAt") or h.get("foundAt") or "")
        if h["checkin"] < lead or seen is None or seen < unseen:
            ch.expire(hotels, i)
    active = lambda: [i for i, h in hotels.items() if h.get("status") == "active"]
    rating = lambda h: h.get("rating") or 0
    groups = defaultdict(list)
    for i in active():
        groups[hotels[i]["name"].strip().lower()].append(i)
    for ids in groups.values():
        _keep_best(hotels, ids, 1, ch)
    groups = defaultdict(list)
    for i in active():
        groups[hotels[i]["city"]].append(i)
    for ids in groups.values():
        _keep_best(hotels, ids, C.MAX_ACTIVE_PER_CITY, ch, tie=rating)
    _keep_best(hotels, active(), C.MAX_ACTIVE_HOTELS, ch, tie=rating)


def meta(prev: dict, now: datetime, routes_scanned: int, flights: Changes, deals: dict,
         hotels_scanned: int, hotel_cities: int, hotel_ch: Changes, hotels: dict) -> dict:
    m = dict(prev)
    ts = iso(now)
    m.update(lastRunAt=ts, routesScanned=routes_scanned,
             dealsActive=sum(1 for d in deals.values() if d.get("status") == "active"),
             dealsNew=len(flights.created), hotelsLastRunAt=ts, hotelsScanned=hotels_scanned,
             hotelsActive=sum(1 for h in hotels.values() if h.get("status") == "active"),
             hotelsNew=len(hotel_ch.created), hotelCities=hotel_cities)
    return m
