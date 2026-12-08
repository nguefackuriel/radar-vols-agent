"""Hotels: scan Google Hotels in 25 cities (H1-H3) and check hotel pages (H5)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from .config import HOTEL_CITIES, HOTEL_FRIDAYS, HOTEL_MIN_PCT, HOTEL_MIN_RATING, HOTEL_MIN_REVIEWS, HOTEL_WINDOW
from .parsers import HotelCheck, HotelScan, parse_hotel_check, parse_hotel_scan, same_hotel
from .util import dates_match, fridays, hotel_search_url, reviews_count

log = logging.getLogger("radar.hotels")


PAGE_NOT_LOADED = "page not loaded"


def rnd(x: float) -> int:
    """Round to nearest, 0.5 goes up (like Math.round)."""
    return int(x + 0.5)


@dataclass
class CityPlan:
    index: int
    query: str
    city: str
    checkin: date
    checkout: date

    @property
    def url(self) -> str:
        return hotel_search_url(self.query, self.checkin, self.checkout)


def plan(today: date, cities=HOTEL_CITIES) -> list[CityPlan]:
    """City number i uses Friday F((i + day of month) mod 5), stay Friday -> Sunday."""
    fr = fridays(today, *HOTEL_WINDOW, HOTEL_FRIDAYS)
    out = []
    for j, (q, city) in enumerate(cities):
        i = HOTEL_CITIES.index((q, city)) if (q, city) in HOTEL_CITIES else j   # number in the full list
        f = fr[(i + today.day) % len(fr)]
        out.append(CityPlan(i, q, city, f, f + timedelta(days=2)))
    return out


def scan_city(browser, p: CityPlan) -> tuple[HotelScan | None, str]:
    scan = None
    for attempt in range(2):
        try:
            scan = parse_hotel_scan(browser.run(p.url, "hotel_scan"))
        except Exception as e:
            log.warning("Hotels %s: %s", p.city, e)
            scan = None
            continue
        if dates_match(scan.shown_dates, p.checkin.isoformat(), p.checkout.isoformat()) and scan.filter_on:
            return scan, ""
    if scan is None:
        return None, f"Hotels {p.city}: page not loaded"
    if not dates_match(scan.shown_dates, p.checkin.isoformat(), p.checkout.isoformat()):
        return None, f"Hotels {p.city}: wrong dates shown ('{scan.shown_dates}'), city skipped"
    return scan, f"Hotels {p.city}: 'Offres spéciales' filter not turned on"


def scan_hotels(browser, plans: list[CityPlan]):
    scans: list[tuple[CityPlan, HotelScan]] = []
    problems: list[str] = []
    for p in plans:
        scan, problem = scan_city(browser, p)
        if problem:
            problems.append(problem)
        if scan is not None:
            scans.append((p, scan))
            log.info("Hotels %s (%s): offers=%d, kept=%d", p.city, p.checkin, scan.offers, len(scan.rows))
    return scans, problems


@dataclass
class HotelCandidate:
    name: str
    city: str
    checkin: str
    checkout: str
    url: str
    kind: str = "B"
    doc_id: str = ""
    pct: int = 0
    price: int = 0
    rating: float | None = None
    reviews: str = ""
    category: str = ""


@dataclass
class HotelResult:
    cand: HotelCandidate
    check: HotelCheck | None
    confirmed: bool = False
    reason: str = ""
    price: int = 0
    pct: int = 0
    usual: int = 0
    saving: int = 0
    rating: float | None = None
    reviews: str = ""


def judge(cand: HotelCandidate, hc: HotelCheck) -> HotelResult:
    """Confirmation rules (H5)."""
    r = HotelResult(cand, hc)
    if not same_hotel(hc.name, cand.name):
        r.reason = f"other name: {hc.name[:50]}"
        return r
    if not dates_match(hc.shown_dates, cand.checkin, cand.checkout):
        r.reason = f"other dates: {hc.shown_dates}"
        return r
    if not hc.low:
        r.reason = f"trend: {hc.trend or 'missing'}"
        return r
    if not hc.price or not hc.pct:
        r.reason = "no price or no usual price on the page"
        return r
    if hc.pct < HOTEL_MIN_PCT:
        r.reason = f"discount too small ({hc.pct} %)"
        return r
    rating, reviews = (hc.rating, hc.reviews) if hc.rating is not None else (cand.rating, cand.reviews)
    if rating is None or rating < HOTEL_MIN_RATING or reviews_count(reviews) < HOTEL_MIN_REVIEWS:
        r.reason = f"rating {rating} / {reviews} reviews"
        return r
    usual = rnd(hc.price / (1 - hc.pct / 100))
    r.confirmed, r.price, r.pct, r.usual, r.saving = True, hc.price, hc.pct, usual, usual - hc.price
    r.rating, r.reviews = rating, reviews
    return r


def verify_hotel(browser, cand: HotelCandidate) -> HotelResult:
    hc = None
    for attempt in range(2):            # second try only if the page did not load
        try:
            hc = parse_hotel_check(browser.run(cand.url, "hotel_check", settle_ms=2000))
        except Exception as e:
            log.warning("fiche %s : %s", cand.name, e)
            hc = None
            continue
        if hc.name:
            break
    if hc is None or not hc.name:
        return HotelResult(cand, hc, reason=PAGE_NOT_LOADED)
    return judge(cand, hc)
