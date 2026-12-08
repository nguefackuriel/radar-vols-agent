"""Ligne de commande : radar run | sync | compare | doctor | llm-check."""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from . import config as C
from . import dataset
from .config import Settings
from .store import Store
from .util import flights_url, local_today, utc_now

log = logging.getLogger("radar")


def _llm(s: Settings, store, wait: int | None = None):
    from .llm import LLM
    return LLM(s.llm_base_url, s.llm_model, s.llm_api_key, store, s.llm_wait_s if wait is None else wait,
               backend=s.llm_backend)


# ------------------------------------------------------------------ run
def cmd_run(a, s: Settings) -> int:
    from .browser import Browser
    from .graph import Ctx, run
    if a.mode:
        s.mode = a.mode
    store = Store(s.db_path)
    llm = None if a.no_llm else _llm(s, store)
    ctx_kw = {}
    if a.quick:
        ctx_kw = dict(explore_pages={"YUL": ["Europe"], "BTV": ["anywhere"]}, hotel_cities=C.HOTEL_CITIES[10:12],
                      limits={"flights": 4, "hotels": 3, "flight_rechecks": 2, "hotel_rechecks": 2})
    with Browser(s) as browser:
        ctx = Ctx(settings=s, store=store, browser=browser, llm=llm, only=a.only, **ctx_kw)
        out = run(ctx)
    print(out.get("alert", ""))
    print(f"\nDossier de l'exécution : {s.run_dir(ctx.day)}")
    return 0


# ------------------------------------------------------------------ sync
def cmd_sync(a, s: Settings) -> int:
    """Copie l'état publié par l'agent en production dans la base locale (avant de passer en mode réel)."""
    from .geo import Geo
    ref = dataset.fetch_reference()
    store = Store(s.db_path)
    store.replace_all(dataset.to_docs(ref))
    n = Geo(store).seed(ref.get("deals", []))
    print(f"{len(ref['deals'])} vols et {len(ref['hotels'])} hôtels importés ; {n} villes apprises.")
    return 0


# ------------------------------------------------------------------ compare
def cmd_compare(a, s: Settings) -> int:
    from .compare import append_history, compare, load, markdown
    day = a.date or local_today(utc_now()).isoformat()
    rd = s.data_dir / "runs" / day
    if not (rd / "data.json").exists():
        print(f"Pas d'exécution open source le {day} ({rd}).")
        return 1
    start, oss = load(rd / "start.json"), load(rd / "data.json")
    prod = load(Path(a.reference)) if a.reference else dataset.fetch_reference()
    if prod.get("meta", {}).get("lastRunAt", "")[:10] < day and not a.force:
        print(f"L'agent en production n'a pas encore publié son exécution du {day} "
              f"(dernière : {prod.get('meta', {}).get('lastRunAt')}). Réessaie plus tard ou --force.")
        return 2
    run_info = load(rd / "run.json") if (rd / "run.json").exists() else None
    r = compare(start, prod, oss, day, run_info)
    recheck = _recheck(s, r) if a.recheck else None
    out = s.reports_dir
    out.mkdir(parents=True, exist_ok=True)
    md = markdown(r, recheck)
    (out / f"{day}.md").write_text(md, encoding="utf-8")
    append_history(out / "history.csv", r)
    print(md)
    if a.push:
        from .publish import push_files
        changed = push_files(s, s.reports_repo, {f"reports/{day}.md": out / f"{day}.md",
                                                 "reports/history.csv": out / "history.csv"},
                             f"Rapport du mode ombre ({day})")
        print("Rapport publié." if changed else "Rapport inchangé.")
    return 0


def _recheck(s: Settings, r: dict) -> dict:
    """Revérifie tout de suite les vols trouvés par un seul des deux agents."""
    from .browser import Browser
    from .flights import FlightCandidate, verify_flight
    d = r["_detail"]
    items = [("production", d["cf"][k]) for k in d["flights_prod_only"]] + \
            [("open source", d["of"][k]) for k in d["flights_oss_only"]]
    lines, ok = [], 0
    with Browser(s) as b:
        for who, x in items[:30]:
            c = FlightCandidate(x["origin"], x["dest"], x["destCity"], x["country"], x["region"], x["depart"],
                                x["ret"], x["url"], kind="A")
            res = verify_flight(b, c)
            n = res.numbers
            ok += bool(n and n[3] >= C.FLIGHT_MIN_PCT)
            verdict = f"confirmé à {n[0]} $ (−{n[3]} %)" if n else (res.error or "tendance non confirmée")
            lines.append(f"[{who}] {x['origin']}→{x['dest']} {x['depart']} ({x['price']} $, −{x['pct']} %) : {verdict}")
    return {"lines": lines, "confirmed": ok, "checked": len(lines)}


# ------------------------------------------------------------------ doctor
def cmd_doctor(a, s: Settings) -> int:
    import httpx
    from .browser import Browser
    from .parsers import parse_explore, parse_flight_check, parse_hotel_scan
    from .hotels import plan
    results = []

    def check(name, fn):
        t0 = time.time()
        try:
            ok, info = fn()
        except Exception as e:
            ok, info = False, f"{type(e).__name__}: {e}"
        results.append((ok, name, info))
        print(f"{'✔' if ok else '✘'} {name} — {info} ({time.time() - t0:.0f} s)", flush=True)

    store = Store(":memory:")
    llm = _llm(s, store, wait=a.wait)

    def llm_json():
        from .geo import Geo
        g = Geo(store, llm).resolve(["Archipel de Santorin", "Reykjavík", "Cracovie"])
        return len(g) == 3, ", ".join(f"{k} → {v['iata']}" for k, v in g.items()) or "aucune réponse"
    check("modèle local (JSON contraint)", llm_json)

    def llm_tools():
        tools = {"add": ({"description": "additionne", "parameters": {"type": "object", "properties": {
            "a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]}}, lambda a, b: a + b),
                 "answer": ({"description": "réponse finale", "parameters": {"type": "object", "properties": {
                     "value": {"type": "integer"}}, "required": ["value"]}}, lambda value: value)}
        v = llm.run_tools([{"role": "user", "content": "Calcule 1234 + 4321 avec l'outil add, puis donne la "
                                                       "réponse avec answer."}], tools, "doctor", "answer", 6)
        return v == 5555, f"réponse {v}"
    check("modèle local (appels d'outils)", llm_tools)

    today = local_today(utc_now())
    with Browser(s) as b:
        def explore():
            p = parse_explore(b.run(C.EXPLORE_URL.format(origin="YUL", region="Europe"), "explore"))
            return len(p.rows) > 5, f"« {p.title} », {len(p.rows)} destinations"
        check("Google Flights Explorer", explore)

        def gf():
            dep = today + timedelta(days=40)
            fc = parse_flight_check(b.run(flights_url("YUL", "LIS", dep.isoformat(),
                                                      (dep + timedelta(days=7)).isoformat()), "flight_check"))
            return bool(fc.price), f"« {fc.title} », prix {fc.price}, tendance « {fc.trend[:70]} »"
        check("Google Flights (vérification)", gf)

        def gh():
            p = plan(today, C.HOTEL_CITIES[10:11])[0]
            sc = parse_hotel_scan(b.run(p.url, "hotel_scan"))
            return sc.filter_on and sc.offers > 0, f"{sc.city} | {sc.shown_dates} | offres={sc.offers} | lues={sc.read}"
        check("Google Hôtels", gh)

    for site in C.SIGNAL_SITES:
        check(f"site {site['source']}", lambda site=site: (lambda r: (r.status_code == 200, f"HTTP {r.status_code}"))(
            httpx.get(site["url"], timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})))
    check("data.json de la production", lambda: (lambda d: (bool(d.get("deals")),
          f"{len(d['deals'])} vols, dernière exécution {d['meta'].get('lastRunAt')}"))(dataset.fetch_reference()))
    if s.git_token:
        from .publish import _git
        check("jeton GitHub", lambda: (bool(_git(["ls-remote", f"https://github.com/{s.site_repo}.git", "HEAD"],
                                                  None, s.git_token, s)), s.site_repo))
    if s.smtp_user:
        import smtplib, ssl
        def smtp():
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ssl.create_default_context(), timeout=30) as m:
                m.login(s.smtp_user, s.smtp_password)
            return True, f"connexion {s.smtp_user} (aucun envoi)"
        check("SMTP", smtp)
    bad = [n for ok, n, _ in results if not ok]
    print("\nTout est prêt." if not bad else f"\nÀ corriger : {', '.join(bad)}")
    return 1 if bad else 0


def load_dotenv(path: Path) -> None:
    """Lit .env (KEY=valeur) sans écraser les variables déjà définies."""
    import os
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ.setdefault(k.strip(), v)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="radar", description="Agent Radar Vols (open source)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="exécution complète")
    r.add_argument("--mode", choices=["shadow", "live"])
    r.add_argument("--only", choices=["all", "flights", "hotels"], default="all")
    r.add_argument("--quick", action="store_true", help="essai rapide (2 pages Explorer, 2 villes)")
    r.add_argument("--no-llm", action="store_true", help="sans modèle (cache géo seulement, pas de signaux)")
    sub.add_parser("sync", help="importer l'état publié par l'agent en production")
    c = sub.add_parser("compare", help="rapport du mode ombre")
    c.add_argument("--date")
    c.add_argument("--reference", help="data.json de la production (sinon téléchargé)")
    c.add_argument("--recheck", action="store_true", help="revérifier les écarts sur Google Flights")
    c.add_argument("--push", action="store_true", help="publier le rapport dans le dépôt de l'agent")
    c.add_argument("--force", action="store_true")
    d = sub.add_parser("doctor", help="vérifier le modèle, Google, les sites et les accès")
    d.add_argument("--wait", type=int, default=60, help="secondes d'attente du modèle")
    a = p.parse_args(argv)
    load_dotenv(Path(".env"))
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return {"run": cmd_run, "sync": cmd_sync, "compare": cmd_compare, "doctor": cmd_doctor}[a.cmd](a, s)


if __name__ == "__main__":
    sys.exit(main())
