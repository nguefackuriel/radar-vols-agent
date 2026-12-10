"""The JavaScript extractors run in a real Chromium on pages that look like Google
(same text structure as the real pages). Checks the async wrapper and the output formats."""
import os

import pytest

from radar.browser import load_js, wrap
from radar.parsers import parse_explore, parse_flight_check, parse_hotel_check, parse_hotel_scan

pw = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def page():
    try:
        p = pw.sync_playwright().start()
        kw = {"executable_path": os.environ["CHROMIUM_PATH"]} if os.environ.get("CHROMIUM_PATH") else {}
        b = p.chromium.launch(**kw)
    except Exception as e:  # no browser on the test machine
        pytest.skip(f"Chromium indisponible : {e}")
    pg = b.new_page()
    yield pg
    b.close()
    p.stop()


def _divs(lines):
    return "".join(f"<div>{l}</div>" for l in lines)


def test_explore_js(page):
    rows = ["Paris", "15–22 janv. 2027", "Sans escale", "7 h", "680 $CA",
            "Athènes", "18–25 janv. 2027", "1 escale", "17 h 10 min", "1 115 $CA",
            "Miami", "30 nov. – 8 déc.", "346 $CA", "1 escale", "3 h 51 min"]   # old layout
    page.set_content(f"<title>Montréal vers Europe | Explorer</title><main>{_divs(rows)}</main>")
    out = page.evaluate(wrap(load_js("explore")))
    p = parse_explore(out)
    assert p.title == "Montréal vers Europe | Explorer" and p.count == 3
    assert [(r.city, r.stops, r.duration, r.price) for r in p.rows] == [
        ("Paris", "Sans escale", "7 h", 680), ("Athènes", "1 escale", "17 h 10 min", 1115),
        ("Miami", "1 escale", "3 h 51 min", 346)]


def test_flight_check_js(page):
    page.set_content(
        "<title>Burlington vers Austin | Google Flights</title><body>"
        "<div>Meilleurs vols à partir de 457 $CA</div>"
        "<div>Tendances des prix</div><div>Le prix des vols est actuellement bas : ils coûtent 104 $CA de moins que "
        "le prix habituel pour votre recherche</div>"
        "<div aria-label=\"À partir de 457 dollars canadiens aller-retour (prix total). Vol avec United, 1 escale. "
        "Durée totale : 6 h 52 min.\">vol</div></body>")
    fc = parse_flight_check(page.evaluate(wrap(load_js("flight_check"))))
    assert fc.confirmed and fc.numbers() == (457, 561, 104, 19) and fc.airline == "United"
    assert fc.duration == "6 h 52 min"


def test_hotel_check_js(page):
    page.set_content(
        "<title>A Banff Boutique Inn : Hôtels Google</title><body>"
        "<input value='ven. 8 janv.'><input value='dim. 10 janv.'>"
        + _divs(["A Banff Boutique Inn", "4,7", "(230)", "•", "hôtel trois étoiles",
                 "121 Cave Ave, Banff, AB T1L 1B7", "Prix par nuit", "117 $", "49% de moins",
                 "Les prix sont actuellement bas"]) + "</body>")
    hc = parse_hotel_check(page.evaluate(wrap(load_js("hotel_check"))))
    assert (hc.name, hc.trend, hc.price, hc.pct) == ("A Banff Boutique Inn", "sont actuellement bas", 117, 49)
    assert hc.address == "121 Cave Ave, Banff, AB T1L 1B7" and hc.stars == 3 and hc.rating == 4.7
    assert hc.reviews == "230" and hc.shown_dates == "ven. 8 janv. → dim. 10 janv."


def test_hotel_scan_js(page):
    cards = []
    for name, price, pct, rating, rev in [("A Banff Boutique Inn", 117, 49, "4,7", "230"),
                                          ("Banff Inn", 125, 38, "4,1", "1,0 k"),
                                          ("Hôtel ordinaire", 150, 10, "4,5", "500"),
                                          ("Mal noté", 90, 40, "3,1", "800")]:
        cards.append(f"<div class=c><a aria-label='Prix à partir de {price} $, {name} OFFRE SPÉCIALE {pct}% de moins' "
                     f"href='/travel/search?q=x&amp;ved=abc&amp;ts=1'>{name}</a>"
                     f"<div>{rating}</div><div>({rev})</div></div>")
    page.set_content("<title>Trouvez un hébergement à Banff – Hôtels Google</title><body>"
                     "<input value='ven. 8 janv.'><input value='dim. 10 janv.'><div>4 résultats</div>"
                     + "".join(cards) + "</body>")
    s = parse_hotel_scan(page.evaluate(wrap(load_js("hotel_scan"))))
    assert s.city == "Banff" and s.shown_dates == "ven. 8 janv. → dim. 10 janv." and not s.filter_on
    assert [(r.name, r.price, r.pct, r.rating, r.reviews) for r in s.rows] == [
        ("A Banff Boutique Inn", 117, 49, 4.7, "230"), ("Banff Inn", 125, 38, 4.1, "1,0 k")]
    assert s.rows[0].url == "https://www.google.com/travel/search?q=x&ts=1"


def test_itinerary_price_fallback(page):
    """Page with no "à partir de ... $CA" line: the price comes from the first itinerary listed."""
    from radar.flights import add_itinerary_price
    from radar.parsers import parse_flight_check

    labels = ["Prix le plus bas : 300 dollars canadiens",
              "À partir de 457 dollars canadiens aller-retour (prix total). Vol avec United, 1 escale.",
              "À partir de 410 dollars canadiens aller-retour (prix total). Vol avec Spirit, 2 escales.",
              "Sélectionner le vol"]
    page.set_content("<title>Burlington vers Austin | Google Flights</title><body>"
                     "<div>Le prix des vols est actuellement bas : ils coûtent 104 $CA de moins que "
                     "le prix habituel pour votre recherche</div>"
                     + "".join(f"<div aria-label=\"{l}\">x</div>" for l in labels) + "</body>")

    class B:
        def eval(self, script):
            from radar.browser import load_js, wrap
            return str(page.evaluate(wrap(load_js(script))))

    fc = parse_flight_check(page.evaluate(wrap(load_js("flight_check"))))
    assert fc.price is None and fc.trend
    add_itinerary_price(B(), fc)
    assert fc.price == 457 and fc.airline == "United" and fc.numbers() == (457, 561, 104, 19)
    assert fc.price_source == "first itinerary, lowest listed 410"
