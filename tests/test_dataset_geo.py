import json
import subprocess
import sys
from pathlib import Path

from conftest import NOW, FakeLLM
from radar import dataset
from radar.geo import Geo, describe, threshold_region
from radar.store import Store


def test_build_reproduces_published_data_json(reference):
    """Import the production data.json, then export it again: byte for byte identical."""
    docs = dataset.to_docs(reference)
    assert len(docs["deals"]) == len(reference["deals"]) and len(docs["hotels"]) == len(reference["hotels"])
    out = dataset.build(docs["deals"], docs["hotels"], docs["meta"]["status"], NOW)
    assert dataset.dumps(out) == dataset.dumps(reference)


def test_build_matches_tools_build_data(tmp_path, reference):
    """Same result as tools/build_data.py (reference copy in tests/fixtures)."""
    exp = tmp_path / "export"
    docs = dataset.to_docs(reference)
    for col in ("deals", "hotels"):
        (exp / col).mkdir(parents=True)
        for i, d in docs[col].items():
            (exp / col / f"{i}.json").write_text(json.dumps({"data": d}, ensure_ascii=False), encoding="utf-8")
    (exp / "meta").mkdir()
    (exp / "meta" / "status.json").write_text(json.dumps(reference["meta"]), encoding="utf-8")
    script = Path(__file__).parent / "fixtures" / "build_data_reference.py"
    subprocess.run([sys.executable, str(script), str(exp), str(tmp_path / "data.json")], check=True,
                   capture_output=True)
    theirs = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    ours = dataset.build(docs["deals"], docs["hotels"], dict(reference["meta"]))
    assert theirs["deals"] == ours["deals"] and theirs["hotels"] == ours["hotels"]
    assert theirs["meta"]["dealsActive"] == ours["meta"]["dealsActive"]


def test_geo_seed_and_regions(reference):
    store = Store(":memory:")
    g = Geo(store)
    assert g.seed(reference["deals"]) > 50
    hit = g.lookup("Lisbonne")
    assert hit["iata"] == "LIS" and hit["country"] == "Portugal" and hit["region"] == "Europe"
    # country and region come from the code, with the production conventions
    for d in reference["deals"]:
        info = describe(d["dest"])
        assert (info["country"], info["region"]) == (d["country"], d["region"]), d["dest"]
    assert threshold_region("Afrique", "MA") == "Afrique du Nord"
    assert threshold_region("Afrique", "SN") == "Afrique subsaharienne"


def test_geo_llm_with_validation():
    store = Store(":memory:")
    llm = FakeLLM()
    g = Geo(store, llm)
    out = g.resolve(["Archipel de Santorin", "Reykjavík", "Ville inconnue"])
    assert out["Archipel de Santorin"]["iata"] == "JTR" and out["Archipel de Santorin"]["country"] == "Grèce"
    assert out["Reykjavík"]["region"] == "Europe"
    assert "Ville inconnue" not in out          # code XXX refused, even after the second try
    assert llm.calls == 2
    again = g.resolve(["Archipel de Santorin"])   # now cached
    assert again["Archipel de Santorin"]["iata"] == "JTR" and llm.calls == 2


def test_shadow_start_state_is_before_todays_production_run(monkeypatch):
    from radar import dataset

    class R:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    seen = []

    def get(url, **kw):
        seen.append((url, kw.get("params")))
        if "api.github.com" in url:
            return R([{"sha": "abc1234def"}])
        if "/abc1234def/" in url:
            return R({"meta": {"lastRunAt": "2026-12-07T14:14:00Z"}, "deals": [], "hotels": []})
        return R({"meta": {"lastRunAt": "2026-12-08T13:24:00Z"}, "deals": [], "hotels": []})

    monkeypatch.setattr(dataset.httpx, "get", get)
    data, where = dataset.fetch_start_reference("2026-12-08")
    assert data["meta"]["lastRunAt"].startswith("2026-12-07") and "abc1234" in where
    assert seen[1][1]["until"] == "2026-12-08T05:00:00Z"          # midnight in Montreal
    data, where = dataset.fetch_start_reference("2026-12-09")
    assert data["meta"]["lastRunAt"].startswith("2026-12-08") and where == "latest version"
