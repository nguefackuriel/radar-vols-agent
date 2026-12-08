"""Small deterministic helpers: Google Flights links, French dates, text cleanup."""
from __future__ import annotations

import base64
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Toronto")

# ------------------------------------------------------------------ Lien Google Flights
# Same encoder as the original agent (tfs parameter, round trip, 1 adult, economy).

def _s(f: int, b: bytes | str) -> bytes:
    b = b.encode() if isinstance(b, str) else b
    return bytes([(f << 3) | 2, len(b)]) + b


def _leg(d: str, a: str, b: str) -> bytes:
    return _s(3, _s(2, d) + _s(13, _s(2, a)) + _s(14, _s(2, b)))


def flights_url(origin: str, dest: str, depart: str, ret: str) -> str:
    info = _leg(depart, origin, dest) + _leg(ret, dest, origin) + bytes([0x42, 1, 1, 0x48, 1, 0x98, 1, 1])
    tfs = base64.urlsafe_b64encode(info).decode().rstrip("=")
    return f"https://www.google.com/travel/flights/search?tfs={tfs}&curr=CAD&hl=fr&gl=CA"


# ------------------------------------------------------------------ Texte

def norm(s: str) -> str:
    """Lower case, no accents or punctuation, single spaces (to compare names)."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return s.strip()


def spaces(s: str) -> str:
    """Replace no-break and thin spaces with normal spaces."""
    return re.sub(r"[    ]", " ", s or "")


def digits(s: str) -> int | None:
    d = re.sub(r"\D", "", s or "")
    return int(d) if d else None


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^A-Za-z0-9]+", "-", s)
    return s.strip("-")


def hotel_id(city: str, name: str, checkin: str) -> str:
    return f"H-{slug(city)}-{slug(name)[:40].strip('-')}-{checkin}"


def deal_id(origin: str, dest: str, depart: str) -> str:
    return f"{origin}-{dest}-{depart}"


# ------------------------------------------------------------------ Dates

MONTHS = {
    "janv": 1, "janvier": 1, "fevr": 2, "fevrier": 2, "fev": 2, "mars": 3, "avr": 4, "avril": 4,
    "mai": 5, "juin": 6, "juil": 7, "juillet": 7, "aout": 8, "sept": 9, "septembre": 9,
    "oct": 10, "octobre": 10, "nov": 11, "novembre": 11, "dec": 12, "decembre": 12,
}
MONTH_NAMES = ["", "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
               "septembre", "octobre", "novembre", "décembre"]
MONTH_ABBR = ["", "janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.",
              "oct.", "nov.", "déc."]
DAY_ABBR = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]


def month_num(word: str) -> int | None:
    return MONTHS.get(norm(word).replace(" ", ""))


_RANGE = re.compile(
    r"^(\d{1,2})(?:\s([a-zéûè]+)\.?)?(?:\s(\d{4}))?\s?–\s?(\d{1,2})\s([a-zéûè]+)\.?(?:\s(\d{4}))?$", re.I)


def parse_range(text: str, today: date) -> tuple[date, date] | None:
    """'15–22 janv. 2027', '24 janv. – 1 févr. 2027', '30 nov. – 8 déc.' -> (depart, return)."""
    m = _RANGE.match(spaces(text).strip())
    if not m:
        return None
    d1, m1, y1, d2, m2, y2 = m.groups()
    mon2 = month_num(m2)
    mon1 = month_num(m1) if m1 else mon2
    if not mon1 or not mon2:
        return None
    if y2:
        year2 = int(y2)
        year1 = int(y1) if y1 else (year2 - 1 if mon1 > mon2 else year2)
    else:
        year1 = int(y1) if y1 else today.year
        try:
            if date(year1, mon1, int(d1)) < today - timedelta(days=1):
                year1 += 1
        except ValueError:
            return None
        year2 = year1 + 1 if mon2 < mon1 else year1
    try:
        return date(year1, mon1, int(d1)), date(year2, mon2, int(d2))
    except ValueError:
        return None


_SHORT = re.compile(r"(\d{1,2})\s+([a-zéûè]+)\.?")


def parse_shown_dates(text: str) -> list[tuple[int, int]]:
    """'ven. 8 janv. → dim. 10 janv.' -> [(8, 1), (10, 1)] (day, month)."""
    out = []
    for d, mo in _SHORT.findall(spaces(text)):
        n = month_num(mo)
        if n:
            out.append((int(d), n))
    return out


def dates_match(shown: str, checkin: str, checkout: str) -> bool:
    got = parse_shown_dates(shown)
    a, b = date.fromisoformat(checkin), date.fromisoformat(checkout)
    return len(got) >= 2 and got[0] == (a.day, a.month) and got[1] == (b.day, b.month)


def fridays(today: date, lo: int = 12, hi: int = 45, count: int = 5) -> list[date]:
    """`count` Fridays from today + lo (they fall before today + hi, except when the
    window holds only 4: then the next Friday is used)."""
    d = today + timedelta(days=lo)
    d += timedelta(days=(4 - d.weekday()) % 7)
    return [d + timedelta(days=7 * k) for k in range(count)]


def hotel_query(city_query: str, checkin: date, checkout: date) -> str:
    """Google Hotels query in French, e.g. 'hôtels à Banff du 8 janvier au 10 janvier 2027'."""
    return (f"hôtels à {city_query} du {checkin.day} {MONTH_NAMES[checkin.month]} "
            f"au {checkout.day} {MONTH_NAMES[checkout.month]} {checkout.year}")


def hotel_search_url(city_query: str, checkin: date, checkout: date) -> str:
    from .config import HOTEL_URL
    return HOTEL_URL.format(q=quote(hotel_query(city_query, checkin, checkout)))


def duration_minutes(s: str) -> int | None:
    m = re.match(r"^\s*(\d+)\s?h(?:\s(\d+)\s?min)?", spaces(s or ""))
    return int(m.group(1)) * 60 + int(m.group(2) or 0) if m else None


def stops_count(s: str) -> int | None:
    s = norm(s)
    if not s:
        return None
    if "sans escale" in s or s == "direct":
        return 0
    m = re.search(r"(\d+) escale", s)
    return int(m.group(1)) if m else None


def stops_label(n: int) -> str:
    return "Direct" if n == 0 else ("1 escale" if n == 1 else f"{n} escales")


def reviews_count(s: str) -> int:
    """'230' -> 230 ; '1,0 k' -> 1000 ; '1,5 k' -> 1500."""
    s = spaces(s or "").strip().lower()
    m = re.match(r"^([\d\s]+(?:[,.]\d+)?)\s*k$", s)
    if m:
        return int(round(float(m.group(1).replace(" ", "").replace(",", ".")) * 1000))
    return digits(s) or 0


def rating_num(s: str) -> float | None:
    try:
        return float(spaces(s).strip().replace(",", "."))
    except (ValueError, AttributeError):
        return None


# ------------------------------------------------------------------ Heure

def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def local_today(now: datetime) -> date:
    return now.astimezone(TZ).date()


def fr_range(depart: str, ret: str) -> str:
    """French date range for emails: 'du 24 janv. au 1 févr. 2027'."""
    a, b = date.fromisoformat(depart), date.fromisoformat(ret)
    left = f"{a.day} {MONTH_ABBR[a.month]}" + (f" {a.year}" if a.year != b.year else "")
    return f"du {left} au {b.day} {MONTH_ABBR[b.month]} {b.year}"


def fr_weekend(checkin: str, checkout: str, nights: int = 2) -> str:
    """French weekend for emails: 'du ven. 23 au dim. 25 oct., 2 nuits'."""
    a, b = date.fromisoformat(checkin), date.fromisoformat(checkout)
    left = f"{DAY_ABBR[a.weekday()]} {a.day}" + (f" {MONTH_ABBR[a.month]}" if a.month != b.month else "")
    return f"du {left} au {DAY_ABBR[b.weekday()]} {b.day} {MONTH_ABBR[b.month]}, {nights} nuits"
