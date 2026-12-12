from datetime import date

from conftest import fixture
from radar.hotels import HotelCandidate, judge, plan
from radar.parsers import (parse_explore, parse_flight_check, parse_hotel_check, parse_hotel_scan,
                           title_matches_origin)
from radar.util import (dates_match, flights_url, fr_range, fr_weekend, fridays, hotel_id, hotel_query,
                        parse_range, reviews_count)


def test_flights_url_is_identical_to_production():
    # link published by the production agent for BTV -> AUS
    assert flights_url("BTV", "AUS", "2027-04-24", "2027-05-01") == (
        "https://www.google.com/travel/flights/search?tfs=GhoSCjIwMjctMDQtMjRqBRIDQlRWcgUSA0FVUxoaEgoyMDI3LTA1LTAxag"
        "USA0FVU3IFEgNCVFZCAQFIAZgBAQ&curr=CAD&hl=fr&gl=CA")


def test_production_urls_match_for_all_deals(reference):
    for d in reference["deals"]:
        assert flights_url(d["origin"], d["dest"], d["depart"], d["ret"]) == d["url"], d["url"]


def test_parse_ranges():
    t = date(2026, 12, 8)
    assert parse_range("15–22 janv. 2027", t) == (date(2027, 1, 15), date(2027, 1, 22))
    assert parse_range("24 janv. – 1 févr. 2027", t) == (date(2027, 1, 24), date(2027, 2, 1))
    assert parse_range("30 mai – 7 juin 2027", t) == (date(2027, 5, 30), date(2027, 6, 7))
    assert parse_range("21–30 mai 2027", t) == (date(2027, 5, 21), date(2027, 5, 30))
    assert parse_range("28 déc. – 4 janv. 2027", t) == (date(2026, 12, 28), date(2027, 1, 4))
    assert parse_range("28 déc. – 4 janv.", t) == (date(2026, 12, 28), date(2027, 1, 4))
    assert parse_range("30 nov. – 8 déc.", date(2026, 11, 11)) == (date(2026, 11, 30), date(2026, 12, 8))
    assert parse_range("15 – 22 août 2027", t) == (date(2027, 8, 15), date(2027, 8, 22))
    assert parse_range("Paris", t) is None


def test_hotel_dates_and_query():
    assert fridays(date(2026, 12, 8)) == [date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 8),
                                          date(2027, 1, 15), date(2027, 1, 22)]
    p = plan(date(2026, 12, 8))
    assert p[10].city == "Banff" and p[10].checkin == date(2027, 1, 15)   # F((10 + 8) mod 5) = F3
    assert p[18].city == "St. John's" and "Saint-Jean%20de%20Terre-Neuve" in p[18].url
    assert hotel_query("Banff", date(2027, 1, 8), date(2027, 1, 10)) == "hôtels à Banff du 8 janvier au 10 janvier 2027"
    assert dates_match("ven. 8 janv. → dim. 10 janv.", "2027-01-08", "2027-01-10")
    assert not dates_match("ven. 15 janv. → dim. 17 janv.", "2027-01-08", "2027-01-10")
    assert reviews_count("1,0 k") == 1000 and reviews_count("1,5 k") == 1500 and reviews_count("230") == 230
    assert hotel_id("Banff", "Chateau Canmore", "2026-10-23") == "H-Banff-Chateau-Canmore-2026-10-23"
    assert hotel_id("St. John's", "Sheraton Hotel Newfoundland", "2027-01-08").startswith("H-St-John-s-Sheraton")
    assert fr_range("2027-01-24", "2027-02-01") == "du 24 janv. au 1 févr. 2027"
    assert fr_weekend("2026-10-23", "2026-10-25") == "du ven. 23 au dim. 25 oct., 2 nuits"


def test_parse_explore_fixture():
    p = parse_explore(fixture("explore_yul_europe.txt"), "YUL", "Europe")
    assert p.title == "Montréal vers Europe | Explorer" and p.count == 7 and len(p.rows) == 7
    r = p.rows[2]
    assert (r.city, r.dates, r.stops, r.duration, r.price) == ("Athènes", "18–25 janv. 2027", "1 escale",
                                                               "17 h 10 min", 1115)
    # old layout (price before stops): same output format
    old = parse_explore("Montréal vers Toutes destinations | Explorer | 1 destinations\n"
                        "Miami;30 nov. – 8 déc.;1 escale;3 h 51 min;346")
    assert old.rows[0].price == 346


def test_parse_flight_check_fixture():
    fc = parse_flight_check(fixture("flight_check_btv_aus.txt"))
    assert fc.price == 457 and fc.below_usual == 104 and fc.level == "bas" and fc.confirmed
    assert fc.numbers() == (457, 561, 104, 19)
    assert fc.airline == "United" and fc.stops == 1 and fc.duration == "6 h 52 min"
    assert title_matches_origin(fc.title, "Burlington") and not title_matches_origin(fc.title, "Montréal")
    other = parse_flight_check("Montréal vers Paris | Google Flights ## 690 ## Les prix sont actuellement "
                               "habituels pour votre recherche ## À partir de 690 dollars canadiens aller-retour. "
                               "Vol sans escale avec Air Transat. ## Durée totale : 7 h")
    assert not other.confirmed and other.level == "habituel" and other.stops == 0 and other.airline == "Air Transat"


def test_parse_hotel_scan_fixture():
    s = parse_hotel_scan(fixture("hotel_scan_banff.txt"))
    assert s.city == "Banff" and s.filter_on and s.offers == 11 and s.read == 18 and len(s.rows) == 8
    assert s.rows[0].reviews_n == 1000 and s.rows[1].pct == 49 and s.rows[1].rating == 4.7


def test_hotel_check_fixture_reproduces_published_numbers(reference):
    hc = parse_hotel_check(fixture("hotel_check_banff.txt"))
    assert hc.low and hc.price == 117 and hc.pct == 49 and hc.province_code == "AB" and hc.locality == "Banff"
    assert hc.stars == 3 and hc.rating == 4.7 and hc.reviews == "230"
    c = HotelCandidate("A Banff Boutique Inn", "Banff", "2027-01-08", "2027-01-10", "u", rating=4.7, reviews="229")
    r = judge(c, hc)
    assert r.confirmed and (r.price, r.usual, r.saving, r.pct) == (117, 229, 112, 49)
    pub = [h for h in reference["hotels"] if h["name"] == "A Banff Boutique Inn" and h["checkin"] == "2027-01-08"][0]
    assert (pub["price"], pub["usual"], pub["saving"], pub["pct"]) == (117, 229, 112, 49)
    bad = judge(HotelCandidate("Autre hôtel", "Banff", "2027-01-08", "2027-01-10", "u"), hc)
    assert not bad.confirmed
    wrong_dates = judge(HotelCandidate("A Banff Boutique Inn", "Banff", "2027-01-15", "2027-01-17", "u"), hc)
    assert not wrong_dates.confirmed


def test_production_numbers_follow_rules(reference):
    for d in reference["deals"]:
        assert d["usual"] == d["price"] + d["saving"]
        assert abs(d["pct"] - d["saving"] / d["usual"] * 100) <= 0.5 + 1e-9
    for h in reference["hotels"]:
        assert h["saving"] == h["usual"] - h["price"]


def test_hotel_plan_matches_production_history(reference):
    """Every hotel found by the production agent was found on the date given by plan()."""
    import collections
    by = collections.defaultdict(set)
    for h in reference["hotels"]:
        by[h["foundAt"][:10]].add((h["city"], h["checkin"]))
    checked = 0
    for day in sorted(by)[-6:]:
        exp = {p.city: p.checkin.isoformat() for p in plan(date.fromisoformat(day))}
        for city, checkin in by[day]:
            assert exp[city] == checkin, (day, city)
            checked += 1
    assert checked > 50


def test_rental_hotel_name_is_cut_at_the_bar():
    from radar.parsers import short_hotel_name
    long = ("Privilege Mont-Tremblant | Rent a Chalet or Condo a Louer | Golf and Ski Resort | "
            "Laurentides / Laurentians CITQ #310097")
    assert short_hotel_name(long) == "Privilege Mont-Tremblant"
    assert short_hotel_name("Hôtel|Spa Le Nordik") == "Hôtel|Spa Le Nordik"
