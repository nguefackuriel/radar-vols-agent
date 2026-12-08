"""Hôtels : balayage de Google Hôtels dans 25 villes (H1-H3) et vérification des fiches (H5)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from .config import HOTEL_CITIES, HOTEL_FRIDAYS, HOTEL_MIN_PCT, HOTEL_MIN_RATING, HOTEL_MIN_REVIEWS, HOTEL_WINDOW
from .parsers import HotelCheck, HotelScan, parse_hotel_check, parse_hotel_scan, same_hotel
from .util import dates_match, fridays, hotel_search_url, reviews_count

log = logging.getLogger("radar.hotels")


def rnd(x: float) -> int:
    """arrondi au plus proche, 0,5 vers le haut (comme Math.round)."""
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
    """La ville n° i utilise le vendredi F((i + jour du mois) mod 5), séjour vendredi -> dimanche."""
    fr = fridays(today, *HOTEL_WINDOW, HOTEL_FRIDAYS)
    out = []
    for j, (q, city) in enumerate(cities):
        i = HOTEL_CITIES.index((q, city)) if (q, city) in HOTEL_CITIES else j   # numéro dans la liste complète
        f = fr[(i + today.day) % len(fr)]
        out.append(CityPlan(i, q, city, f, f + timedelta(days=2)))
    return out


def scan_city(browser, p: CityPlan) -> tuple[HotelScan | None, str]:
    scan = None
    for attempt in range(2):
        try:
            scan = parse_hotel_scan(browser.run(p.url, "hotel_scan"))
        except Exception as e:
            log.warning("Hôtels %s : %s", p.city, e)
            scan = None
            continue
        if dates_match(scan.shown_dates, p.checkin.isoformat(), p.checkout.isoformat()) and scan.filter_on:
            return scan, ""
    if scan is None:
        return None, f"Hôtels {p.city} : page non chargée"
    if not dates_match(scan.shown_dates, p.checkin.isoformat(), p.checkout.isoformat()):
        return None, f"Hôtels {p.city} : dates affichées incorrectes (« {scan.shown_dates} »), ville ignorée"
    return scan, f"Hôtels {p.city} : filtre « Offres spéciales » non activé"


def scan_hotels(browser, plans: list[CityPlan]):
    scans: list[tuple[CityPlan, HotelScan]] = []
    problems: list[str] = []
    for p in plans:
        scan, problem = scan_city(browser, p)
        if problem:
            problems.append(problem)
        if scan is not None:
            scans.append((p, scan))
            log.info("Hôtels %s (%s) : offres=%d, retenus=%d", p.city, p.checkin, scan.offers, len(scan.rows))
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
    """Règles de confirmation H5."""
    r = HotelResult(cand, hc)
    if not same_hotel(hc.name, cand.name):
        r.reason = f"nom différent : {hc.name[:50]}"
        return r
    if not dates_match(hc.shown_dates, cand.checkin, cand.checkout):
        r.reason = f"dates différentes : {hc.shown_dates}"
        return r
    if not hc.low:
        r.reason = f"tendance : {hc.trend or 'absente'}"
        return r
    if not hc.price or not hc.pct or hc.pct < HOTEL_MIN_PCT:
        r.reason = f"rabais insuffisant ({hc.pct} %)"
        return r
    rating, reviews = (hc.rating, hc.reviews) if hc.rating is not None else (cand.rating, cand.reviews)
    if rating is None or rating < HOTEL_MIN_RATING or reviews_count(reviews) < HOTEL_MIN_REVIEWS:
        r.reason = f"note {rating} / {reviews} avis"
        return r
    usual = rnd(hc.price / (1 - hc.pct / 100))
    r.confirmed, r.price, r.pct, r.usual, r.saving = True, hc.price, hc.pct, usual, usual - hc.price
    r.rating, r.reviews = rating, reviews
    return r


def verify_hotel(browser, cand: HotelCandidate) -> HotelResult:
    hc = None
    for attempt in range(2):            # une seconde tentative seulement si la fiche ne s'est pas chargée
        try:
            hc = parse_hotel_check(browser.run(cand.url, "hotel_check", settle_ms=2000))
        except Exception as e:
            log.warning("fiche %s : %s", cand.name, e)
            hc = None
            continue
        if hc.name:
            break
    if hc is None or not hc.name:
        return HotelResult(cand, hc, reason="fiche non chargée")
    return judge(cand, hc)
