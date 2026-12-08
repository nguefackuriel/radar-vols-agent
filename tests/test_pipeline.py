"""Exécution complète du graphe en mode ombre, avec un faux navigateur (sorties réelles rejouées)
et un faux modèle. Vérifie l'enchaînement des étapes, la base, data.json, les courriels et le rapport."""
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
    # le signal Cancún et des routes Explorer sont confirmés (tendance « actuellement bas » rejouée)
    assert "YQB-CUN-2027-02-02" in new_f
    assert any(i.startswith("YUL-") and i.split("-")[1] in ("CDG", "LIS", "VLC", "KEF", "JTR", "KRK", "ATH")
               for i in new_f)
    d = next(x for x in data["deals"] if x["origin"] == "YQB" and x["dest"] == "CUN" and x["depart"] == "2027-02-02")
    assert d["source"] == "Flytrippers" and d["price"] == 457 and d["region"] == "Mexique"
    # hôtels : Banff (n° 10) et Montréal (n° 0) le 15 janv., selon le calendrier de la production
    new_h = run_info["hotels"]["new"]
    assert any(i.startswith("H-Banff-") and i.endswith("2027-01-15") for i in new_h)
    assert any(i.startswith("H-Montreal-") and i.endswith("2027-01-15") for i in new_h)
    assert data["meta"]["routesScanned"] == 7 and data["meta"]["hotelCities"] == 2
    assert data["meta"]["dealsNew"] == len(new_f) and data["meta"]["hotelsNew"] == len(new_h)
    # mode ombre : brouillons de courriels, rien d'envoyé, aucune mention d'outil
    mails = {p.name: p.read_text() for p in (rd / "emails").iterdir()}
    assert set(mails) == {"stellakarl2001.txt", "nguefackuriel.txt"}
    assert "Réponds à ce courriel pour ne plus recevoir" in mails["stellakarl2001.txt"]
    assert "nguefackuriel.github.io/radar-vols-montreal" in mails["stellakarl2001.txt"]
    for txt in mails.values():
        for word in ("cl" + "aude", "anth" + "ropic"):     # aucun nom d'outil dans les courriels
            assert word not in txt.lower()
    assert "Mode ombre" in out["alert"]
    # la comparaison avec elle-même est parfaite
    r = compare(start, data, data, "2026-12-08", run_info)
    assert r["flights_route_jaccard"] == 1.0 and r["hotels_name_jaccard"] == 1.0
    assert r["flights_new_oss"] == len(new_f)
    assert "Mode ombre — 2026-12-08" in markdown(r)


def test_run_without_trend_publishes_nothing_new(tmp_path, reference):
    ctx = make_ctx(tmp_path, reference, FakeBrowser(trend=False))
    run(ctx)
    run_info = json.loads((ctx.settings.run_dir("2026-12-08") / "run.json").read_text())
    assert run_info["flights"]["new"] == []
    # le signal sans tendance mais au prix annoncé + 10 % au plus passe en « À vérifier »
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
    assert "n'apparaît dans aucune page" in err                      # prix inventé refusé
    _, err = r._check({"destination": "Cancún", "price": 420, "published": "2026-11-30", "months": ["2027-02"]}, site)
    assert "trop ancien" in err
    _, err = r._check({"origin": "JFK", "destination": "Cancún", "price": 420, "published": "2026-12-07"}, site)
    assert "hors zone" in err
    assert r.fetch("https://evil.example.com/")["erreur"] == "domaine non autorisé"
