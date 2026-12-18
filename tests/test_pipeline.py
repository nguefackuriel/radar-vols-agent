"""Full graph run in shadow mode, with a fake browser (real outputs replayed) and a fake
model. Checks the step chain, the database, data.json, the emails and the report."""
import json
from datetime import date

from conftest import NOW, FakeBrowser, FakeLLM, fixture
from radar import dataset
from radar.compare import compare, markdown
from radar.config import Settings
from radar.graph import Ctx, run
from radar.signals import Signal, SignalReader
from radar.store import Store


class FakeSignals:
    def read_all(self):
        return [Signal("Flytrippers", "YQB", "Cancún", 420, "Sunwing", "2026-12-07", "a",
                       [("2027-02-02", "2027-02-09")])], []


def make_ctx(tmp_path, reference, browser):
    s = Settings()
    s.mode, s.data_dir, s.reports_dir = "shadow", tmp_path / "data", tmp_path / "reports"
    store = Store(s.db_path)
    return Ctx(settings=s, store=store, browser=browser, llm=FakeLLM(), now=NOW,
               explore_pages={"YUL": ["Europe"], "BTV": ["anywhere"]},
               hotel_cities=[("Banff", "Banff"), ("Montréal", "Montréal")],
               reference=reference, signal_reader=FakeSignals())


def test_full_run_shadow(tmp_path, reference):
    b = FakeBrowser()
    ctx = make_ctx(tmp_path, reference, b)
    out = run(ctx)
    rd = ctx.settings.run_dir("2026-12-08")
    data = json.loads((rd / "data.json").read_text())
    start = json.loads((rd / "start.json").read_text())
    assert start == reference
    run_info = json.loads((rd / "run.json").read_text())
    new_f = run_info["flights"]["new"]
    # the Cancún lead and Explorer routes are confirmed (replayed "actuellement bas" trend)
    assert "YQB-CUN-2027-02-02" in new_f
    assert any(i.startswith("YUL-") and i.split("-")[1] in ("CDG", "LIS", "VLC", "KEF", "JTR", "KRK", "ATH")
               for i in new_f)
    d = next(x for x in data["deals"] if x["origin"] == "YQB" and x["dest"] == "CUN" and x["depart"] == "2027-02-02")
    assert d["source"] == "Flytrippers" and d["price"] == 457 and d["region"] == "Mexique"
    # hotels: Banff (no. 10) and Montréal (no. 0) on Jan 15, as in the production calendar
    new_h = run_info["hotels"]["new"]
    assert any(i.startswith("H-Banff-") and i.endswith("2027-01-15") for i in new_h)
    assert any(i.startswith("H-Montreal-") and i.endswith("2027-01-15") for i in new_h)
    assert data["meta"]["routesScanned"] == 7 and data["meta"]["hotelCities"] == 2
    # every Explorer route has a reason (selected, skipped, or its rank)
    routes = json.loads((rd / "routes.json").read_text())
    assert len(routes) >= 5 and all(v["status"] for v in routes.values())
    assert any(v["status"].startswith("selected") for v in routes.values())
    from radar.compare import compare, markdown
    prod = json.loads(json.dumps(data))
    fake = dict(prod["deals"][0], origin="YUL", dest="ZZZ", destCity="Nulle part", depart="2027-03-01",
                ret="2027-03-08", status="active", foundAt="2026-12-08T13:24:00Z", source="Explorer")
    prod["deals"].append(fake)
    md = markdown(compare(start, prod, data, "2026-12-08"), None, routes)
    assert "Why the open source agent missed them" in md and "not on any Explorer page" in md
    assert data["meta"]["dealsNew"] == len(new_f) and data["meta"]["hotelsNew"] == len(new_h)
    # shadow mode: email drafts, nothing sent, no tool name
    mails = {p.name: p.read_text() for p in (rd / "emails").iterdir()}
    assert set(mails) == {"stellakarl2001.txt", "nguefackuriel.txt"}
    assert "Réponds à ce courriel pour ne plus recevoir" in mails["stellakarl2001.txt"]
    assert "nguefackuriel.github.io/radar-vols-montreal" in mails["stellakarl2001.txt"]
    for txt in mails.values():
        for word in ("cl" + "aude", "anth" + "ropic"):     # no tool name in the emails
            assert word not in txt.lower()
    assert "Mode ombre" in out["alert"]
    # comparing a run with itself gives a perfect score
    r = compare(start, data, data, "2026-12-08", run_info)
    assert r["flights_route_jaccard"] == 1.0 and r["hotels_name_jaccard"] == 1.0
    assert r["flights_new_oss"] == len(new_f)
    assert "Shadow mode report, 2026-12-08" in markdown(r)


def test_run_without_trend_publishes_nothing_new(tmp_path, reference):
    ctx = make_ctx(tmp_path, reference, FakeBrowser(trend=False))
    run(ctx)
    run_info = json.loads((ctx.settings.run_dir("2026-12-08") / "run.json").read_text())
    assert run_info["flights"]["new"] == []
    # a lead with no trend but a price at most 10 % above the posted one goes to "to check"
    assert [x["dest"] for x in run_info["flights"]["toCheck"]] == ["CUN"]
    assert not (ctx.settings.run_dir("2026-12-08") / "emails" / "stellakarl2001.txt").exists() or \
        run_info["hotels"]["new"]


def test_signal_validation():
    r = SignalReader(llm=None, today=date(2026, 12, 8), http=object())
    r.texts = {"u": "Montréal à Cancún pour 420 $ aller-retour avec Sunwing. Février 2027."}
    site = {"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"}
    ok, err = r._check({"origin": "YUL", "destination": "Cancún", "price": 420, "published": "2026-12-06",
                        "months": ["2027-02"]}, site)
    assert not err and ok.pairs == [("2027-02-09", "2027-02-16"), ("2027-02-23", "2027-03-02")]
    _, err = r._check({"destination": "Cancún", "price": 399, "published": "2026-12-06", "months": ["2027-02"]}, site)
    assert "is not in any page read" in err                      # made-up price refused
    _, err = r._check({"destination": "Cancún", "price": 420, "published": "2026-11-30", "months": ["2027-02"]}, site)
    assert "too old" in err
    _, err = r._check({"origin": "JFK", "destination": "Cancún", "price": 420, "published": "2026-12-07"}, site)
    assert "out of scope" in err
    assert r.fetch("https://evil.example.com/")["error"] == "domain not allowed"


def test_live_starts_from_newer_published_state(tmp_path, reference, monkeypatch):
    from radar import dataset as ds
    ctx = make_ctx(tmp_path, None, FakeBrowser())
    ctx.settings.mode = "live"
    old = json.loads(json.dumps(reference))
    old["meta"]["lastRunAt"] = "2026-12-01T13:23:00Z"
    old["deals"] = old["deals"][:3]
    ctx.store.replace_all(ds.to_docs(old))                 # local database from an older day
    monkeypatch.setattr(ds, "fetch_reference", lambda *a, **k: reference)   # backup agent published since
    run(ctx)
    data = json.loads((ctx.settings.run_dir("2026-12-08") / "data.json").read_text())
    assert data["meta"]["publishedBy"] == "server"
    assert len(data["deals"]) > 3                         # started from the published state, not the local one


def test_email_falls_back_to_starttls_and_counts_late_drop_as_sent(monkeypatch):
    import smtplib
    from radar import notify

    sent = []

    class Drop:
        def __init__(self, *a, **k):
            pass

        def login(self, *a):
            pass

        def send_message(self, msg):
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

        def quit(self):
            pass

    class Plain(Drop):
        def ehlo(self):
            pass

        def starttls(self, **k):
            pass

        def send_message(self, msg):
            sent.append(msg["To"])
            return {}

        def quit(self):
            raise smtplib.SMTPServerDisconnected("closed")   # drop after sending: still sent

    monkeypatch.setattr(smtplib, "SMTP_SSL", Drop)
    monkeypatch.setattr(smtplib, "SMTP", Plain)

    class S:
        smtp_host, smtp_port, smtp_user, smtp_password = "smtp.gmail.com", 465, "nguefackuriel@gmail.com", "pw"

    assert notify.send(S(), [("nguefackuriel@gmail.com", "x", "y")]) == []
    assert sent == ["nguefackuriel@gmail.com"]


def test_email_through_brevo_when_key_is_set(monkeypatch):
    import httpx
    from radar import notify
    calls = []

    def post(url, **kw):
        calls.append((url, kw["json"]))
        return httpx.Response(201, json={"messageId": "x"})

    monkeypatch.setattr(httpx, "post", post)

    class S:
        brevo_api_key, email_from = "xkeysib-test", "nguefackuriel@gmail.com"
        smtp_user = smtp_password = ""

    assert notify.send(S(), [("stellakarl2001@gmail.com", "s", "b"), ("x@evil.com", "s", "b")]) == \
        ["recipient refused: x@evil.com"]
    assert len(calls) == 1 and calls[0][1]["to"] == [{"email": "stellakarl2001@gmail.com"}]
