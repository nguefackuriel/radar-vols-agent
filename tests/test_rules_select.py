import copy
from datetime import date, datetime, timedelta, timezone

from conftest import NOW, fixture
from radar import dataset, rules, select
from radar.flights import FlightCandidate, FlightResult
from radar.hotels import CityPlan, HotelCandidate, HotelResult, judge
from radar.parsers import ExploreRow, parse_flight_check, parse_hotel_check, parse_hotel_scan
from radar.signals import Signal
from radar.util import iso, local_today

TODAY = local_today(NOW)


def deal(o, d, dep, pct=20, price=500, status="active", seen=NOW, dest_city="X"):
    ret = (date.fromisoformat(dep) + timedelta(days=7)).isoformat()
    return {"origin": o, "dest": d, "destCity": dest_city, "country": "", "region": "Europe", "price": price,
            "usual": price + 100, "saving": 100, "pct": pct, "depart": dep, "ret": ret, "url": "u",
            "status": status, "foundAt": iso(seen), "lastSeenAt": iso(seen), "source": "Explorer"}


def test_reference_state_is_a_fixed_point_of_the_rules(reference):
    """The state published by production already follows all our expiry and variety rules."""
    docs = dataset.to_docs(reference)
    deals, hotels = copy.deepcopy(docs["deals"]), copy.deepcopy(docs["hotels"])
    ch = rules.Changes()
    rules.sweep_flights(deals, NOW, TODAY, ch)
    rules.sweep_hotels(hotels, NOW, TODAY, ch)
    assert ch.expired == [] and deals == docs["deals"] and hotels == docs["hotels"]


def test_flight_rechecks_order():
    deals = {
        "a": deal("YUL", "LIS", "2026-12-15"),                                   # departure < 10 days
        "b": deal("YUL", "MAD", "2027-02-01", seen=NOW - timedelta(hours=50)),   # seen 50 h ago
        "c": deal("YUL", "BCN", "2027-02-01", seen=NOW - timedelta(hours=60)),   # older
        "d": deal("YUL", "OPO", "2027-02-01", seen=NOW - timedelta(hours=10)),   # seen yesterday: not checked again
        "e": deal("YUL", "FCO", "2026-12-12", status="expired"),
    }
    out = select.flight_rechecks(deals, NOW, TODAY)
    assert [c.doc_id for c in out] == ["a", "c", "b"] and all(c.kind == "A" for c in out)


def test_flight_new_rules():
    deals = {"x": deal("YUL", "LIS", "2027-02-01", price=600), "y": deal("YQB", "ATH", "2027-02-01"),
             "z": deal("YOW", "ATH", "2027-03-01")}
    geo = {"Lisbonne": {"iata": "LIS", "country": "Portugal", "region": "Europe", "cc": "PT"},
           "Athènes": {"iata": "ATH", "country": "Grèce", "region": "Europe", "cc": "GR"},
           "Paris": {"iata": "CDG", "country": "France", "region": "Europe", "cc": "FR"},
           "Cancún": {"iata": "CUN", "country": "Mexique", "region": "Mexique", "cc": "MX"},
           "Tokyo": {"iata": "HND", "country": "Japon", "region": "Asie", "cc": "JP"},
           "Dakar": {"iata": "DSS", "country": "Sénégal", "region": "Afrique", "cc": "SN"}}
    R = lambda c, dates, price, stops="1 escale", dur="9 h", o="YUL": ExploreRow(c, dates, stops, dur, price, o, "anywhere")
    rows = [
        R("Lisbonne", "1–8 févr. 2027", 580),            # route active, only 3 % cheaper -> skipped
        R("Athènes", "1–8 févr. 2027", 700),             # destination already active twice -> skipped
        R("Paris", "10–12 déc. 2026", 400),              # departure in less than 5 days -> skipped
        R("Paris", "1–8 févr. 2027", 690),               # kept (cheaper of the two Paris rows)
        R("Paris", "3–9 févr. 2027", 710),
        R("Cancún", "1–8 févr. 2027", 420, "3 escales"),  # 3 stops -> skipped
        R("Cancún", "2–9 févr. 2027", 430, "1 escale", "31 h"),   # more than 30 h -> skipped
        R("Tokyo", "1–8 févr. 2027", 1200),
        R("Dakar", "1–8 févr. 2027", 1500),              # above the benchmark: last
    ]
    sig = Signal("YULdeals", "YUL", "Cancún", 399, pairs=[("2027-03-02", "2027-03-09"), ("2027-03-16", "2027-03-23")])
    out = select.flight_new(rows, geo, [sig], {"Cancún": geo["Cancún"]}, deals, TODAY)
    got = [(c.origin, c.dest, c.depart, c.source) for c in out]
    # the lead also tries the dates Google Explorer shows for the same route
    assert got[0] == ("YUL", "CUN", "2027-03-02", "YULdeals")
    assert out[0].alt_dates == [("2027-03-16", "2027-03-23"), ("2027-02-01", "2027-02-08")]
    assert ("YUL", "CDG", "2027-02-01", "Explorer") in got and ("YUL", "CDG", "2027-02-03", "Explorer") not in got
    assert not any(d in ("LIS", "ATH") for _, d, _, _ in got)
    assert got[-1][1] == "DSS"
    # an active route becomes allowed again if the price is at least 10 % lower
    out2 = select.flight_new([R("Lisbonne", "1–8 févr. 2027", 540)], geo, [], {}, deals, TODAY)
    assert [c.dest for c in out2] == ["LIS"]


def test_flight_new_spreads_regions():
    deals = {}
    geo, rows = {}, []
    for i in range(10):
        geo[f"US{i}"] = {"iata": ["MIA", "FLL", "TPA", "MCO", "LAS", "PHX", "AUS", "ORD", "BWI", "SRQ"][i],
                         "country": "États-Unis", "region": "États-Unis", "cc": "US"}
        rows.append(ExploreRow(f"US{i}", "1–8 févr. 2027", "Sans escale", "3 h", 150 + i, "YUL", "anywhere"))
    for i, (c, code) in enumerate([("Lisbonne", "LIS"), ("Porto", "OPO"), ("Madrid", "MAD")]):
        geo[c] = {"iata": code, "country": "", "region": "Europe", "cc": "PT"}
        rows.append(ExploreRow(c, "1–8 févr. 2027", "Sans escale", "7 h", 650 + i, "YUL", "Europe"))
    out = select.flight_new(rows, geo, [], {}, deals, TODAY, limit=6)
    regions = [c.region for c in out]
    assert regions.count("Europe") >= 2 and regions.count("États-Unis") >= 2 and len(out) == 6


def test_apply_flights_create_update_expire_and_caps():
    deals = {"YUL-LIS-2027-02-01": deal("YUL", "LIS", "2027-02-01", pct=20),
             "YUL-MAD-2027-02-01": deal("YUL", "MAD", "2027-02-01", pct=20),
             "YUL-BCN-2026-12-10": deal("YUL", "BCN", "2026-12-10"),                       # departure < 3 days
             "YUL-OPO-2027-02-01": deal("YUL", "OPO", "2027-02-01", seen=NOW - timedelta(days=5))}
    ok = parse_flight_check(fixture("flight_check_btv_aus.txt"))
    no = parse_flight_check(fixture("flight_check_btv_aus.txt").replace("actuellement bas", "habituel"))
    A = lambda d: FlightCandidate("YUL", d, "", "", "", "2027-02-01", "2027-02-08", "u", kind="A",
                                  doc_id=f"YUL-{d}-2027-02-01")
    new = FlightCandidate("BTV", "AUS", "Austin", "États-Unis", "États-Unis", "2027-04-24", "2027-05-01", "u2",
                          source="Explorer")
    sig = FlightCandidate("YUL", "CUN", "Cancún", "Mexique", "Mexique", "2027-03-02", "2027-03-09", "u3",
                          source="YULdeals", seen_price=480)
    nt = parse_flight_check(fixture("flight_check_btv_aus.txt").replace(
        "Le prix des vols est actuellement bas : ils coûtent 104 $CA de moins que le prix habituel pour votre recherche", ""))
    results = [FlightResult(A("LIS"), ok), FlightResult(A("MAD"), no), FlightResult(new, ok), FlightResult(sig, nt)]
    ch = rules.apply_flights(deals, results, NOW, TODAY)
    assert deals["YUL-LIS-2027-02-01"]["price"] == 457 and deals["YUL-LIS-2027-02-01"]["pct"] == 19
    assert deals["YUL-MAD-2027-02-01"]["status"] == "expired"
    assert deals["YUL-BCN-2026-12-10"]["status"] == "expired" and deals["YUL-OPO-2027-02-01"]["status"] == "expired"
    nd = deals["BTV-AUS-2027-04-24"]
    assert ch.created == ["BTV-AUS-2027-04-24"] and nd["airline"] == "United" and nd["stops"] == "1 escale"
    assert nd["note"] == "Départ de Burlington, Vermont." and nd["originCity"] == "Burlington"
    assert (nd["price"], nd["usual"], nd["saving"], nd["pct"]) == (457, 561, 104, 19)
    assert ch.to_check and ch.to_check[0]["dest"] == "CUN" and "YUL-CUN-2027-03-02" not in deals


def test_variety_caps():
    deals = {f"YUL-LIS-2027-0{m}-01": deal("YUL", "LIS", f"2027-0{m}-01", pct=15 + m) for m in range(2, 5)}
    deals.update({f"{o}-ATH-2027-02-01": deal(o, "ATH", "2027-02-01", pct=p)
                  for o, p in [("YUL", 30), ("YQB", 25), ("YOW", 40)]})
    ch = rules.Changes()
    rules.sweep_flights(deals, NOW, TODAY, ch)
    active = sorted(i for i, d in deals.items() if d["status"] == "active")
    assert active == ["YOW-ATH-2027-02-01", "YUL-ATH-2027-02-01", "YUL-LIS-2027-04-01"]


def test_hotel_selection_rules():
    scan = parse_hotel_scan(fixture("hotel_scan_banff.txt"))
    p = CityPlan(10, "Banff", "Banff", date(2027, 1, 8), date(2027, 1, 10))
    hotels = {"H-Banff-Banff-Inn-2027-01-15": {"name": "Banff Inn", "city": "Banff", "checkin": "2027-01-15",
                                               "status": "active", "pct": 30}}
    out = select.hotel_new([(p, scan)], hotels, TODAY)
    names = [c.name for c in out]
    # at most 4 per city, biggest discounts; skipped: Banff Inn (already active), Golden Ridge (20 reviews),
    # The Canmore Hotel Hostel (hostel)
    assert names == ["Banff Woods Lodge", "A Banff Boutique Inn", "The Drake Inn", "Douglas Fir Resort & Chalets"]
    p2 = CityPlan(0, "Montréal", "Montréal", date(2027, 1, 1), date(2027, 1, 3))
    scan2 = parse_hotel_scan(fixture("hotel_scan_banff.txt").replace("Banff Woods Lodge;216;70", "Hôtel Mtl;99;21"))
    out2 = select.hotel_new([(p, scan), (p2, scan2)], {}, TODAY, limit=2)
    assert {c.city for c in out2} == {"Banff", "Montréal"}       # first one hotel per city


def test_apply_hotels():
    hc = parse_hotel_check(fixture("hotel_check_banff.txt"))
    c = HotelCandidate("A Banff Boutique Inn", "Banff", "2027-01-08", "2027-01-10", "u", rating=4.7, reviews="230",
                       category="")
    hotels = {}
    ch = rules.apply_hotels(hotels, [judge(c, hc)], NOW, TODAY)
    h = hotels["H-Banff-A-Banff-Boutique-Inn-2027-01-08"]
    assert ch.created == ["H-Banff-A-Banff-Boutique-Inn-2027-01-08"]
    assert h["province"] == "Alberta" and h["provinceCode"] == "AB" and h["stars"] == 3 and h["note"] == ""
    assert (h["price"], h["usual"], h["saving"], h["pct"], h["nights"]) == (117, 229, 112, 49, 2)
    # second check not confirmed -> expired
    a = HotelCandidate("A Banff Boutique Inn", "Banff", "2027-01-08", "2027-01-10", "u", kind="A",
                       doc_id="H-Banff-A-Banff-Boutique-Inn-2027-01-08")
    bad = parse_hotel_check(fixture("hotel_check_banff.txt").replace("sont actuellement bas", "sont actuellement élevés"))
    ch2 = rules.apply_hotels(hotels, [judge(a, bad)], NOW, TODAY)
    assert hotels["H-Banff-A-Banff-Boutique-Inn-2027-01-08"]["status"] == "expired" and ch2.expired


def test_explore_tries_other_wording_when_region_ignored():
    from radar.flights import scan_explore
    from conftest import fixture

    class Browser:
        def __init__(self):
            self.urls = []

        def run(self, url, script, settle_ms=0):
            self.urls.append(url)
            if "Montreal" in url:          # only the wording with the city name works
                return fixture("explore_yul_europe.txt")
            return fixture("explore_yul_europe.txt").replace("vers Europe", "- Toutes destinations")

    b = Browser()
    rows, problems = scan_explore(b, None, {"YUL": ["Europe"]})
    assert rows and not problems
    assert len(b.urls) == 3 and "Flights%20from%20Montreal%20to%20Europe" in b.urls[-1]


def test_cheaper_deal_replaces_route_even_when_destination_is_full():
    deals = {"a": deal("YUL", "POP", "2027-03-29", price=500), "b": deal("YQB", "POP", "2027-01-21", price=617)}
    geo = {"Puerto Plata": {"iata": "POP", "country": "", "region": "Caraïbes", "cc": "DO"}}
    rows = [ExploreRow("Puerto Plata", "15–22 mars 2027", "Sans escale", "4 h", 408, "YUL", "Caribbean")]
    assert [c.dest for c in select.flight_new(rows, geo, [], {}, deals, TODAY)] == ["POP"]
    rows = [ExploreRow("Puerto Plata", "15–22 mars 2027", "Sans escale", "4 h", 408, "YOW", "Caribbean")]
    assert select.flight_new(rows, geo, [], {}, deals, TODAY) == []      # new route: destination full


def test_each_origin_gets_its_best_routes_checked():
    geo, rows = {}, []
    for i in range(8):
        code = ["MIA", "FLL", "TPA", "MCO", "LAS", "PHX", "AUS", "ORD"][i]
        geo[code] = {"iata": code, "country": "États-Unis", "region": "États-Unis", "cc": "US"}
        rows.append(ExploreRow(code, "1–8 févr. 2027", "Sans escale", "3 h", 150 + i, "YUL", "anywhere"))
    geo["MSY"] = {"iata": "MSY", "country": "États-Unis", "region": "États-Unis", "cc": "US"}
    rows.append(ExploreRow("MSY", "14–22 févr. 2027", "1 escale", "6 h", 426, "BTV", "anywhere"))
    out = select.flight_new(rows, geo, [], {}, {}, TODAY, limit=4)
    assert ("BTV", "MSY") in [(c.origin, c.dest) for c in out]


def test_lead_without_dates_uses_explorer_dates_or_next_months():
    geo = {"Faro": {"iata": "FAO", "country": "Portugal", "region": "Europe", "cc": "PT"},
           "Porto": {"iata": "OPO", "country": "Portugal", "region": "Europe", "cc": "PT"}}
    rows = [ExploreRow("Faro", "9–21 avr. 2027", "1 escale", "9 h", 725, "YUL", "Europe")]
    leads = [Signal("YULdeals", "YUL", "Faro", 584), Signal("YULdeals", "YUL", "Porto", 588)]
    out = select.flight_new(rows, geo, leads, geo, {}, TODAY)
    faro, porto = out[0], out[1]
    assert (faro.dest, faro.depart, faro.ret) == ("FAO", "2027-04-09", "2027-04-21")
    assert porto.dest == "OPO" and porto.depart.startswith("2027-01") and porto.alt_dates[0][0].startswith("2027-02")


def test_lead_months_put_explorer_dates_first():
    geo = {"Faro": {"iata": "FAO", "country": "Portugal", "region": "Europe", "cc": "PT"}}
    rows = [ExploreRow("Faro", "9–21 avr. 2027", "1 escale", "9 h", 725, "YUL", "Europe")]
    lead = Signal("YULdeals", "YUL", "Faro", 584, pairs=[("2027-01-12", "2027-01-19")], months=["2027-01", "2027-04"])
    c = select.flight_new(rows, geo, [lead], geo, {}, TODAY)[0]
    assert (c.depart, c.ret) == ("2027-04-09", "2027-04-21") and c.alt_dates == [("2027-01-12", "2027-01-19")]
