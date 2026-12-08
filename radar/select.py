"""Choix des candidats à vérifier (étapes 2 et H4) : règles déterministes, identiques à l'agent d'origine."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from . import config as C
from .flights import FlightCandidate, explore_dates
from .geo import threshold_region
from .hotels import HotelCandidate
from .parsers import HOSTEL, ExploreRow, HotelScan
from .util import duration_minutes, flights_url, norm, parse_iso, stops_count


def _stale(doc: dict, now: datetime, hours: int) -> bool:
    seen = parse_iso(doc.get("lastSeenAt") or doc.get("foundAt") or "")
    return seen is None or seen < now - timedelta(hours=hours)


# ================================================================ VOLS

def flight_rechecks(deals: dict[str, dict], now: datetime, today: date) -> list[FlightCandidate]:
    """Liste A : départ dans moins de 10 jours, puis lastSeenAt de plus de 40 h (les plus anciens d'abord)."""
    active = [(i, d) for i, d in deals.items() if d.get("status") == "active"]
    soon_lim = (today + timedelta(days=C.FLIGHT_RECHECK_SOON_DAYS)).isoformat()
    soon = sorted([x for x in active if x[1]["depart"] < soon_lim], key=lambda x: (x[1]["depart"], x[0]))
    ids = {i for i, _ in soon}
    stale = sorted([x for x in active if x[0] not in ids and _stale(x[1], now, C.STALE_HOURS)],
                   key=lambda x: (x[1].get("lastSeenAt") or "", x[0]))
    out = []
    for i, d in (soon + stale)[:C.FLIGHT_RECHECK_MAX]:
        out.append(FlightCandidate(
            origin=d["origin"], dest=d["dest"], dest_city=d.get("destCity", ""), country=d.get("country", ""),
            region=d.get("region", ""), depart=d["depart"], ret=d["ret"],
            url=d.get("url") or flights_url(d["origin"], d["dest"], d["depart"], d["ret"]),
            source=d.get("source", "Explorer"), kind="A", doc_id=i, seen_price=d.get("price")))
    return out


def _route_state(deals: dict[str, dict]):
    route_price: dict[tuple[str, str], int] = {}
    dest_count: Counter = Counter()
    for d in deals.values():
        if d.get("status") != "active":
            continue
        k = (d["origin"], d["dest"])
        route_price[k] = min(route_price.get(k, 10 ** 9), int(d.get("price") or 10 ** 9))
        dest_count[d["dest"]] += 1
    return route_price, dest_count


def excluded(origin: str, dest: str, price: int | None, depart: str, stops: str, duration: str,
             route_price: dict, dest_count: Counter, today: date) -> str:
    """Raison d'exclusion de la liste B (chaîne vide si le candidat est admissible)."""
    if depart < (today + timedelta(days=C.FLIGHT_MIN_LEAD_DAYS)).isoformat():
        return "départ dans moins de 5 jours"
    k = (origin, dest)
    if k in route_price and not (price is not None and price <= route_price[k] * (1 - C.ROUTE_BETTER_BY)):
        return "route déjà active"
    if dest_count[dest] >= C.MAX_ACTIVE_PER_DEST:
        return "destination déjà 2 fois active"
    n = stops_count(stops)
    if n is not None and n > C.FLIGHT_MAX_STOPS:
        return "3 escales ou plus"
    m = duration_minutes(duration)
    if m is not None and m > C.FLIGHT_MAX_MINUTES:
        return "plus de 30 heures"
    return ""


def flight_new(rows: list[ExploreRow], geo: dict[str, dict], signals: list, signal_geo: dict[str, dict],
               deals: dict[str, dict], today: date, limit: int = C.FLIGHT_NEW_MAX) -> list[FlightCandidate]:
    """Liste B : tous les signaux, puis les prix Explorer les plus bas (sous les repères d'abord),
    répartis entre les régions (au moins 2 par région quand il y en a)."""
    route_price, dest_count = _route_state(deals)
    taken: set[tuple[str, str]] = set()
    out: list[FlightCandidate] = []

    # 1. signaux des sites d'aubaines, sans condition de prix
    for s in signals:
        g = signal_geo.get(s.destination)
        if not g or len(out) >= limit:
            continue
        dep, ret = s.pairs[0]
        k = (s.origin, g["iata"])
        if k in taken or excluded(s.origin, g["iata"], s.price, dep, "", "", route_price, dest_count, today):
            continue
        taken.add(k)
        out.append(FlightCandidate(
            origin=s.origin, dest=g["iata"], dest_city=s.destination, country=g["country"], region=g["region"],
            depart=dep, ret=ret, url=flights_url(s.origin, g["iata"], dep, ret), source=s.source,
            seen_price=s.price, alt_dates=list(s.pairs[1:]), threshold_region=threshold_region(g["region"], g.get("cc", ""))))

    # 2. Explorer : une seule ligne par route (la moins chère), règles d'exclusion
    best: dict[tuple[str, str], tuple[ExploreRow, dict, tuple[str, str]]] = {}
    for r in rows:
        g = geo.get(r.city)
        dates = explore_dates(r, today)
        if not g or not dates:
            continue
        k = (r.origin, g["iata"])
        if k in taken or excluded(r.origin, g["iata"], r.price, dates[0], r.stops, r.duration,
                                  route_price, dest_count, today):
            continue
        if k not in best or r.price < best[k][0].price:
            best[k] = (r, g, dates)

    def cand(r: ExploreRow, g: dict, dates: tuple[str, str]) -> FlightCandidate:
        tr = threshold_region(g["region"], g.get("cc", ""))
        return FlightCandidate(
            origin=r.origin, dest=g["iata"], dest_city=r.city, country=g["country"], region=g["region"],
            depart=dates[0], ret=dates[1], url=flights_url(r.origin, g["iata"], *dates), source="Explorer",
            seen_price=r.price, stops=r.stops, duration=r.duration, threshold_region=tr)

    pool = [cand(*v) for v in best.values()]
    ratio = lambda c: c.seen_price / C.THRESHOLDS.get(c.threshold_region, 1000)
    pool.sort(key=lambda c: (ratio(c), c.seen_price, c.origin, c.dest))
    under = [c for c in pool if c.seen_price <= C.THRESHOLDS.get(c.threshold_region, 0)]
    over = [c for c in pool if c not in under]

    per_dest = Counter(c.dest for c in out)

    def add(c: FlightCandidate) -> bool:
        if len(out) >= limit or (c.origin, c.dest) in taken or dest_count[c.dest] + per_dest[c.dest] >= C.MAX_ACTIVE_PER_DEST:
            return False
        taken.add((c.origin, c.dest))
        per_dest[c.dest] += 1
        out.append(c)
        return True

    # 2a. au moins 2 par région (sous les repères), régions dans l'ordre de leur meilleure aubaine
    by_region: dict[str, list[FlightCandidate]] = defaultdict(list)
    for c in under:
        by_region[c.threshold_region].append(c)
    for reg in sorted(by_region, key=lambda r: ratio(by_region[r][0])):
        n = 0
        for c in by_region[reg]:
            if n >= C.MIN_PER_REGION:
                break
            n += add(c)
    # 2b. puis les meilleurs rapports prix / repère, sous les repères d'abord
    for c in under + over:
        add(c)
    return out


# ================================================================ HÔTELS

def hotel_rechecks(hotels: dict[str, dict], now: datetime, today: date) -> list[HotelCandidate]:
    active = [(i, h) for i, h in hotels.items() if h.get("status") == "active"]
    soon_lim = (today + timedelta(days=C.FLIGHT_RECHECK_SOON_DAYS)).isoformat()
    soon = sorted([x for x in active if x[1]["checkin"] < soon_lim], key=lambda x: (x[1]["checkin"], x[0]))
    ids = {i for i, _ in soon}
    stale = sorted([x for x in active if x[0] not in ids and _stale(x[1], now, C.STALE_HOURS)],
                   key=lambda x: (x[1].get("lastSeenAt") or "", x[0]))
    return [HotelCandidate(name=h["name"], city=h["city"], checkin=h["checkin"], checkout=h["checkout"],
                           url=h.get("url", ""), kind="A", doc_id=i, pct=h.get("pct", 0), price=h.get("price", 0),
                           rating=h.get("rating"), reviews=str(h.get("reviews", "")))
            for i, h in (soon + stale)[:C.HOTEL_RECHECK_MAX]]


def hotel_new(scans: list[tuple], hotels: dict[str, dict], today: date,
              limit: int = C.HOTEL_NEW_MAX) -> list[HotelCandidate]:
    """Liste B : au plus 4 par ville (plus gros rabais), d'abord un par ville, puis les plus gros rabais."""
    active_names = {norm(h["name"]) for h in hotels.values() if h.get("status") == "active"}
    min_checkin = (today + timedelta(days=C.HOTEL_MIN_LEAD_DAYS)).isoformat()
    per_city: dict[str, list[HotelCandidate]] = {}
    seen: set[str] = set()
    for plan, scan in scans:
        scan: HotelScan
        ci, co = plan.checkin.isoformat(), plan.checkout.isoformat()
        keep = []
        for r in scan.rows:
            if (r.reviews_n < C.HOTEL_MIN_REVIEWS or "une étoile" in r.category or HOSTEL.search(r.name)
                    or norm(r.name) in active_names or ci < min_checkin or r.pct < C.HOTEL_MIN_PCT
                    or r.rating < C.HOTEL_MIN_RATING):
                continue
            keep.append(HotelCandidate(name=r.name, city=plan.city, checkin=ci, checkout=co, url=r.url,
                                       pct=r.pct, price=r.price, rating=r.rating, reviews=r.reviews,
                                       category=r.category))
        keep.sort(key=lambda c: (-c.pct, -(c.rating or 0), c.name))
        per_city[plan.city] = keep[:C.HOTEL_NEW_PER_CITY]

    out: list[HotelCandidate] = []

    def add(c: HotelCandidate) -> None:
        if len(out) < limit and norm(c.name) not in seen:
            seen.add(norm(c.name))
            out.append(c)

    firsts = sorted((v[0] for v in per_city.values() if v), key=lambda c: (-c.pct, c.city))
    for c in firsts:
        add(c)
    rest = sorted((c for v in per_city.values() for c in v[1:]), key=lambda c: (-c.pct, -(c.rating or 0), c.city))
    for c in rest:
        add(c)
    return out
