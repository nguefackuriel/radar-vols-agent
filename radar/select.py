"""Pick the candidates to check (steps 2 and H4): fixed rules, same as the original agent."""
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
    """List A: departure in less than 10 days, then lastSeenAt older than 40 h (oldest first)."""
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
    """Why a list B candidate is skipped (empty string if it is allowed)."""
    if depart < (today + timedelta(days=C.FLIGHT_MIN_LEAD_DAYS)).isoformat():
        return "departure in less than 5 days"
    k = (origin, dest)
    if k in route_price and not (price is not None and price <= route_price[k] * (1 - C.ROUTE_BETTER_BY)):
        return "route already active"
    if dest_count[dest] >= C.MAX_ACTIVE_PER_DEST and k not in route_price:
        return "destination already active twice"   # a cheaper deal on an active route replaces it
    n = stops_count(stops)
    if n is not None and n > C.FLIGHT_MAX_STOPS:
        return "3 stops or more"
    m = duration_minutes(duration)
    if m is not None and m > C.FLIGHT_MAX_MINUTES:
        return "more than 30 hours"
    return ""


def _alt(pairs, explorer) -> list[tuple[str, str]]:
    """Other dates for a lead: its own other pairs, then the dates Google Explorer shows for the route."""
    alt = [tuple(p) for p in pairs[1:]]
    if explorer and explorer[1] not in [tuple(p) for p in pairs]:
        alt.append(explorer[1])
    return alt


def _no_date_pairs(explorer, today: date) -> list[tuple[str, str]]:
    """Dates for a lead whose article gives none: the Explorer dates of the route, else one week
    next month and one the month after (Tuesday after the 8th, like months-only leads)."""
    from .signals import month_pairs
    out = [tuple(explorer[1])] if explorer else []
    first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    second = (first + timedelta(days=32)).replace(day=1)
    out += [month_pairs(first.strftime("%Y-%m"), 1)[0], month_pairs(second.strftime("%Y-%m"), 1)[0]]
    return out[:2]


def flight_new(rows: list[ExploreRow], geo: dict[str, dict], signals: list, signal_geo: dict[str, dict],
               deals: dict[str, dict], today: date, limit: int = C.FLIGHT_NEW_MAX) -> list[FlightCandidate]:
    """List B: all leads, then the lowest Explorer prices (below the benchmarks first),
    spread across regions and departure airports (at least 2 each when there are some)."""
    route_price, dest_count = _route_state(deals)
    taken: set[tuple[str, str]] = set()
    out: list[FlightCandidate] = []

    # Explorer dates for each route (the cheapest row): a lead tries them when its own dates fail
    ex_dates: dict[tuple[str, str], tuple[int, tuple[str, str]]] = {}
    for r in rows:
        g, dates = geo.get(r.city), explore_dates(r, today)
        k = (r.origin, g["iata"]) if g else None
        if k and dates and (k not in ex_dates or r.price < ex_dates[k][0]):
            ex_dates[k] = (r.price, tuple(dates))

    # 1. leads from the deal sites, no price condition
    for s in signals:
        g = signal_geo.get(s.destination)
        if not g or len(out) >= limit:
            continue
        k = (s.origin, g["iata"])
        ex = ex_dates.get(k)
        pairs = list(s.pairs) or _no_date_pairs(ex, today)      # article with no travel dates
        if ex and s.pairs and ex[1][0][:7] in (getattr(s, "months", None) or []):
            pairs = [tuple(ex[1])] + [q for q in pairs if tuple(q) != tuple(ex[1])]   # Explorer dates first
        dep, ret = pairs[0]
        if k in taken or excluded(s.origin, g["iata"], s.price, dep, "", "", route_price, dest_count, today):
            continue
        taken.add(k)
        out.append(FlightCandidate(
            origin=s.origin, dest=g["iata"], dest_city=s.destination, country=g["country"], region=g["region"],
            depart=dep, ret=ret, url=flights_url(s.origin, g["iata"], dep, ret), source=s.source,
            seen_price=s.price, alt_dates=_alt(pairs, ex),
            threshold_region=threshold_region(g["region"], g.get("cc", ""))))

    # 2. Explorer: one row per route (the cheapest), skip rules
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
        replaces = (c.origin, c.dest) in route_price
        if len(out) >= limit or (c.origin, c.dest) in taken or \
                (not replaces and dest_count[c.dest] + per_dest[c.dest] >= C.MAX_ACTIVE_PER_DEST):
            return False
        taken.add((c.origin, c.dest))
        per_dest[c.dest] += 1
        out.append(c)
        return True

    # 2a. at least 2 per region (below the benchmarks), regions ordered by their best deal
    by_region: dict[str, list[FlightCandidate]] = defaultdict(list)
    for c in under:
        by_region[c.threshold_region].append(c)
    for reg in sorted(by_region, key=lambda r: ratio(by_region[r][0])):
        n = 0
        for c in by_region[reg]:
            if n >= C.MIN_PER_REGION:
                break
            n += add(c)
    # 2b. at least 2 per departure airport (BTV and PBG have one page each), best ratio first
    for org in sorted({c.origin for c in pool}):
        n = sum(1 for c in out if c.origin == org)
        for c in [c for c in under + over if c.origin == org]:
            if n >= C.MIN_PER_ORIGIN:
                break
            n += add(c)
    # 2c. then the best price / benchmark ratios, below the benchmarks first
    for c in under + over:
        add(c)
    return out


def explain_routes(rows: list[ExploreRow], geo: dict[str, dict], deals: dict[str, dict], today: date,
                   chosen: list[FlightCandidate]) -> dict[str, dict]:
    """For each Explorer route, why it was or was not checked today (saved in the run folder,
    used by the shadow report to explain the flights only production found)."""
    route_price, dest_count = _route_state(deals)
    info: dict[str, dict] = {}
    for r in rows:
        g = geo.get(r.city)
        if not g:
            info.setdefault(f"{r.origin}-?{r.city}", {"city": r.city, "price": r.price,
                                                      "status": "no airport found for this city"})
            continue
        key = f"{r.origin}-{g['iata']}"
        if key in info and info[key].get("price", 10 ** 9) <= r.price:
            continue
        dates = explore_dates(r, today)
        why = "no usable dates" if not dates else excluded(r.origin, g["iata"], r.price, dates[0], r.stops,
                                                           r.duration, route_price, dest_count, today)
        tr = threshold_region(g["region"], g.get("cc", ""))
        info[key] = {"city": r.city, "price": r.price, "region": tr, "benchmark": C.THRESHOLDS.get(tr),
                     "dates": list(dates) if dates else None, "page": r.region_page.replace("%20", " "),
                     "status": f"skipped: {why}" if why else "not selected"}
    allowed = sorted((k for k, v in info.items() if v["status"] == "not selected"),
                     key=lambda k: (info[k]["price"] / (info[k]["benchmark"] or 1000), info[k]["price"]))
    for i, k in enumerate(allowed, 1):
        info[k]["rank"] = i
        info[k]["status"] = (f"not selected: rank {i} of {len(allowed)} by price / benchmark "
                             f"({info[k]['price']} $ vs {info[k]['benchmark']} $)")
    for i, c in enumerate(x for x in chosen if x.kind == "B"):
        key = f"{c.origin}-{c.dest}"
        info.setdefault(key, {"city": c.dest_city, "price": c.seen_price})
        info[key]["status"] = f"selected (candidate {i + 1}, from {c.source}, dates {c.depart}/{c.ret})"
    return info


# ================================================================ HOTELS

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
    """List B: at most 4 per city (biggest discounts), first one per city, then the biggest discounts."""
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
