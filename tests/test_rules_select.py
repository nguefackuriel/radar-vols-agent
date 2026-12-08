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
    """L'état publié par la production respecte déjà toutes nos règles d'expiration et de variété."""
    docs = dataset.to_docs(reference)
    deals, hotels = copy.deepcopy(docs["deals"]), copy.deepcopy(docs["hotels"])
    ch = rules.Changes()
    rules.sweep_flights(deals, NOW, TODAY, ch)
    rules.sweep_hotels(hotels, NOW, TODAY, ch)
    assert ch.expired == [] and deals == docs["deals"] and hotels == docs["hotels"]


def test_flight_rechecks_order():
    deals = {
        "a": deal("YUL", "LIS", "2026-12-15"),                                   # départ < 10 jours
        "b": deal("YUL", "MAD", "2027-02-01", seen=NOW - timedelta(hours=50)),   # vu il y a 50 h
        "c": deal("YUL", "BCN", "2027-02-01", seen=NOW - timedelta(hours=60)),   # plus ancien
        "d": deal("YUL", "OPO", "2027-02-01", seen=NOW - timedelta(hours=10)),   # vu hier : pas revérifié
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
        R("Lisbonne", "1–8 févr. 2027", 580),            # route active, seulement 3 % moins chère -> exclue
        R("Athènes", "1–8 févr. 2027", 700),             # destination déjà 2 fois active -> exclue
        R("Paris", "10–12 déc. 2026", 400),              # départ dans moins de 5 jours -> exclue
        R("Paris", "1–8 févr. 2027", 690),               # gardée (moins chère des deux lignes Paris)
        R("Paris", "3–9 févr. 2027", 710),
        R("Cancún", "1–8 févr. 2027", 420, "3 escales"),  # 3 escales -> exclue
        R("Cancún", "2–9 févr. 2027", 430, "1 escale", "31 h"),   # plus de 30 h -> exclue
        R("Tokyo", "1–8 févr. 2027", 1200),
        R("Dakar", "1–8 févr. 2027", 1500),              # au-dessus du repère : en dernier
    ]
    sig = Signal("YULdeals", "YUL", "Cancún", 399, pairs=[("2027-03-02", "2027-03-09"), ("2027-03-16", "2027-03-23")])
    out = select.flight_new(rows, geo, [sig], {"Cancún": geo["Cancún"]}, deals, TODAY)
    got = [(c.origin, c.dest, c.depart, c.source) for c in out]
    assert got[0] == ("YUL", "CUN", "2027-03-02", "YULdeals") and out[0].alt_dates == [("2027-03-16", "2027-03-23")]
    assert ("YUL", "CDG", "2027-02-01", "Explorer") in got and ("YUL", "CDG", "2027-02-03", "Explorer") not in got
    assert not any(d in ("LIS", "ATH") for _, d, _, _ in got)
    assert got[-1][1] == "DSS"
    # une route active devient admissible si le prix est au moins 10 % plus bas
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
             "YUL-BCN-2026-12-10": deal("YUL", "BCN", "2026-12-10"),                       # départ < 3 jours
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
    # 4 au plus par ville, les plus gros rabais ; exclus : Banff Inn (déjà active), Golden Ridge (20 avis),
    # The Canmore Hotel Hostel (auberge)
    assert names == ["Banff Woods Lodge", "A Banff Boutique Inn", "The Drake Inn", "Douglas Fir Resort & Chalets"]
    p2 = CityPlan(0, "Montréal", "Montréal", date(2027, 1, 1), date(2027, 1, 3))
    scan2 = parse_hotel_scan(fixture("hotel_scan_banff.txt").replace("Banff Woods Lodge;216;70", "Hôtel Mtl;99;21"))
    out2 = select.hotel_new([(p, scan), (p2, scan2)], {}, TODAY, limit=2)
    assert {c.city for c in out2} == {"Banff", "Montréal"}       # d'abord un hôtel par ville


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
    # recheck non confirmé -> expirée
    a = HotelCandidate("A Banff Boutique Inn", "Banff", "2027-01-08", "2027-01-10", "u", kind="A",
                       doc_id="H-Banff-A-Banff-Boutique-Inn-2027-01-08")
    bad = parse_hotel_check(fixture("hotel_check_banff.txt").replace("sont actuellement bas", "sont actuellement élevés"))
    ch2 = rules.apply_hotels(hotels, [judge(a, bad)], NOW, TODAY)
    assert hotels["H-Banff-A-Banff-Boutique-Inn-2027-01-08"]["status"] == "expired" and ch2.expired
