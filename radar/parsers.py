"""Parse the text output of the four JavaScript extractors (radar/js/*.js).

The scripts are exactly those of the original agent; these functions turn
their output into Python objects, without guessing anything.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .util import digits, norm, rating_num, reviews_count, spaces


# ------------------------------------------------------------------ Explorer

@dataclass
class ExploreRow:
    city: str
    dates: str
    stops: str
    duration: str
    price: int
    origin: str = ""
    region_page: str = ""


@dataclass
class ExplorePage:
    title: str
    count: int
    rows: list[ExploreRow] = field(default_factory=list)


def parse_explore(out: str, origin: str = "", region_page: str = "") -> ExplorePage:
    lines = [l for l in (out or "").split("\n")]
    head = lines[0] if lines else ""
    m = re.match(r"^(.*) \| (\d+) destinations$", head.strip())
    title, count = (m.group(1), int(m.group(2))) if m else (head, 0)
    rows = []
    for line in lines[1:]:
        parts = line.split(";")
        if len(parts) < 5:
            continue
        city, dates, stops, dur, price = ";".join(parts[:-4]), *parts[-4:]
        p = digits(price)
        if not city.strip() or not p:
            continue
        rows.append(ExploreRow(city.strip(), dates.strip(), stops.strip(), dur.strip(), p, origin, region_page))
    return ExplorePage(title.strip(), count, rows)


# ------------------------------------------------------------------ Flight check

@dataclass
class FlightCheck:
    title: str
    price: int | None
    trend: str
    aria: str
    duration: str
    below_usual: int | None = None   # X in "X $CA de moins que le prix habituel"
    level: str = ""                  # bas | habituel | eleve | ""
    airline: str = ""
    stops: int | None = None
    price_source: str = "page"       # page ("à partir de ... $CA") or first itinerary (no such line)

    @property
    def confirmed(self) -> bool:
        return self.level == "bas" and bool(self.below_usual) and bool(self.price)

    def numbers(self) -> tuple[int, int, int, int] | None:
        """(price, usual, saving, pct) by the rule: usual = price + X ; pct = round(X / usual * 100)."""
        if not self.confirmed:
            return None
        usual = self.price + self.below_usual
        return self.price, usual, self.below_usual, int(self.below_usual / usual * 100 + 0.5)


def parse_flight_check(out: str) -> FlightCheck:
    parts = [p.strip() for p in (out or "").split(" ## ")]
    parts += [""] * (5 - len(parts))
    title, price, trend, aria, dur = parts[:5]
    fc = FlightCheck(title=title, price=digits(price), trend=trend, aria=aria,
                     duration=re.sub(r"^Durée totale\s*:\s*", "", spaces(dur)).strip())
    t = spaces(trend)
    m = re.search(r"([\d ]+)\s?\$CA de moins que le prix habituel", t)
    fc.below_usual = digits(m.group(1)) if m else None
    tl = norm(t)
    if "actuellement bas" in tl:
        fc.level = "bas"
    elif "eleve" in tl:
        fc.level = "eleve"
    elif "habituel" in tl:
        fc.level = "habituel"
    a = spaces(aria)
    m = re.search(r"\bavec (.+?)(?:,|\.(?:\s|$))", a)
    fc.airline = m.group(1).strip() if m else ""
    al = norm(a)
    if "sans escale" in al or "vol direct" in al:
        fc.stops = 0
    else:
        m = re.search(r"(\d+) escale", al)
        fc.stops = int(m.group(1)) if m else None
    return fc


def title_matches_origin(title: str, origin_city: str) -> bool:
    """'Burlington vers Austin | Google Flights' starts with the departure city."""
    t = norm(title)
    return " vers " in f" {t} " and t.startswith(norm(origin_city))


# ------------------------------------------------------------------ City scan (Google Hotels)

@dataclass
class HotelRow:
    name: str
    price: int
    pct: int
    rating: float
    reviews: str
    category: str
    url: str

    @property
    def reviews_n(self) -> int:
        return reviews_count(self.reviews)


@dataclass
class HotelScan:
    city: str
    shown_dates: str
    filter_on: bool
    offers: int
    read: int
    rows: list[HotelRow] = field(default_factory=list)


def parse_hotel_scan(out: str) -> HotelScan:
    lines = (out or "").split("\n")
    head = [p.strip() for p in lines[0].split(" | ")] if lines else []
    head += [""] * (5 - len(head))
    city = re.sub(r"^Trouvez un h[ée]bergement\s+(?:à|a)\s+", "", spaces(head[0]), flags=re.I).strip()
    kv = {}
    for p in head[2:]:
        if "=" in p:
            k, v = p.split("=", 1)
            kv[k.strip()] = v.strip()
    scan = HotelScan(city=city, shown_dates=head[1], filter_on=kv.get("filtre offres") == "oui",
                     offers=digits(kv.get("offres", "")) or 0, read=digits(kv.get("lues", "")) or 0)
    for line in lines[1:]:
        parts = line.split(";")
        if len(parts) < 7:
            continue
        name = short_hotel_name(";".join(parts[:-6]))
        price, pct, rating, reviews, cat, url = [p.strip() for p in parts[-6:]]
        r = rating_num(rating)
        if not name or not digits(price) or not digits(pct) or r is None:
            continue
        scan.rows.append(HotelRow(name, digits(price), digits(pct), r, reviews, cat, url))
    return scan


# ------------------------------------------------------------------ Hotel page

STARS = {"une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5}


@dataclass
class HotelCheck:
    name: str
    trend: str
    price: int | None
    pct: int | None
    address: str
    category: str
    rating: float | None
    reviews: str
    shown_dates: str
    url: str

    @property
    def low(self) -> bool:
        return self.trend == "sont actuellement bas"

    @property
    def stars(self) -> int | None:
        m = re.search(r"h[ôo]tel (une|deux|trois|quatre|cinq) [ée]toiles?", self.category or "")
        return STARS[m.group(1)] if m else None

    @property
    def province_code(self) -> str:
        m = re.search(r", (QC|ON|BC|AB|MB|SK|NS|NB|PE|NL|YT|NT|NU) [A-Z]\d[A-Z] ?\d[A-Z]\d$", self.address or "")
        return m.group(1) if m else ""

    @property
    def locality(self) -> str:
        parts = [p.strip() for p in (self.address or "").split(",")]
        return parts[-2] if len(parts) >= 3 else ""


def short_hotel_name(name: str) -> str:
    """Rental listings put a sales pitch after '|' ("Privilege Mont-Tremblant | Rent a Chalet ...
    CITQ #310097"): keep the name before it, as the production agent does."""
    return re.split(r"\s+\|\s+", (name or "").strip())[0].strip()


def parse_hotel_check(out: str) -> HotelCheck:
    p = [x.strip() for x in (out or "").split(" ## ")]
    p += [""] * (10 - len(p))
    return HotelCheck(name=short_hotel_name(p[0]), trend=p[1], price=digits(p[2]), pct=digits(p[3]), address=spaces(p[4]),
                      category=p[5], rating=rating_num(p[6]) if p[6] else None, reviews=p[7],
                      shown_dates=p[8], url=p[9])


def same_hotel(a: str, b: str) -> bool:
    x, y = norm(a), norm(b)
    return bool(x) and (x == y or x in y or y in x)


HOSTEL = re.compile(r"(?-i:\bHI\b)|hostel|auberge de jeunesse", re.I)
