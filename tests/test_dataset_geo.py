import json
import subprocess
import sys
from pathlib import Path

from conftest import NOW, FakeLLM
from radar import dataset
from radar.geo import Geo, describe, threshold_region
from radar.store import Store


def test_build_reproduces_published_data_json(reference):
    """Import du data.json de production puis réexport : octet pour octet identique."""
    docs = dataset.to_docs(reference)
    assert len(docs["deals"]) == len(reference["deals"]) and len(docs["hotels"]) == len(reference["hotels"])
    out = dataset.build(docs["deals"], docs["hotels"], docs["meta"]["status"], NOW)
    assert dataset.dumps(out) == dataset.dumps(reference)


def test_build_matches_tools_build_data(tmp_path, reference):
    """Même résultat que tools/build_data.py (copie de référence dans les tests)."""
    exp = tmp_path / "export"
    docs = dataset.to_docs(reference)
    for col in ("deals", "hotels"):
        (exp / col).mkdir(parents=True)
        for i, d in docs[col].items():
            (exp / col / f"{i}.json").write_text(json.dumps({"data": d}, ensure_ascii=False), encoding="utf-8")
    (exp / "meta").mkdir()
    (exp / "meta" / "status.json").write_text(json.dumps(reference["meta"]), encoding="utf-8")
    script = Path(__file__).parent / "build_data_reference.py"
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
    # pays et région déduits du code, avec les conventions de la production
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
    assert "Ville inconnue" not in out          # code XXX refusé, même après la seconde tentative
    assert llm.calls == 2
    again = g.resolve(["Archipel de Santorin"])   # désormais en cache
    assert again["Archipel de Santorin"]["iata"] == "JTR" and llm.calls == 2
