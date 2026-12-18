"""Command line: radar run | sync | compare | doctor."""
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
    print(f"\nRun folder: {s.run_dir(ctx.day)}")
    return 0


# ------------------------------------------------------------------ sync
def cmd_sync(a, s: Settings) -> int:
    """Copy the state published by the production agent into the local database (before going live)."""
    from .geo import Geo
    ref = dataset.fetch_reference()
    store = Store(s.db_path)
    store.replace_all(dataset.to_docs(ref))
    n = Geo(store).seed(ref.get("deals", []))
    print(f"{len(ref['deals'])} flights and {len(ref['hotels'])} hotels imported; {n} cities learned.")
    return 0


# ------------------------------------------------------------------ compare
def cmd_compare(a, s: Settings) -> int:
    from .compare import append_history, compare, load, markdown
    day = a.date or local_today(utc_now()).isoformat()
    rd = s.data_dir / "runs" / day
    if not (rd / "data.json").exists():
        print(f"No open source run on {day} ({rd}).")
        return 1
    start, oss = load(rd / "start.json"), load(rd / "data.json")
    prod = load(Path(a.reference)) if a.reference else dataset.fetch_reference()
    if prod.get("meta", {}).get("lastRunAt", "")[:10] < day and not a.force:
        print(f"The production agent has not published its {day} run yet "
              f"(last: {prod.get('meta', {}).get('lastRunAt')}). Try again later or use --force.")
        return 2
    run_info = load(rd / "run.json") if (rd / "run.json").exists() else None
    r = compare(start, prod, oss, day, run_info)
    recheck = _recheck(s, r) if a.recheck else None
    out = s.reports_dir
    out.mkdir(parents=True, exist_ok=True)
    routes = load(rd / "routes.json") if (rd / "routes.json").exists() else None
    md = markdown(r, recheck, routes)
    (out / f"{day}.md").write_text(md, encoding="utf-8")
    append_history(out / "history.csv", r)
    print(md)
    if a.push:
        from .publish import push_files
        changed = push_files(s, s.reports_repo, {f"reports/{day}.md": out / f"{day}.md",
                                                 "reports/history.csv": out / "history.csv"},
                             f"Shadow mode report ({day})")
        print("Report published." if changed else "Report unchanged.")
    return 0


def _recheck(s: Settings, r: dict) -> dict:
    """Check again right now the flights found by only one of the two agents."""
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
            verdict = f"confirmed at {n[0]} $ (-{n[3]} %)" if n else (res.error or "trend not confirmed")
            lines.append(f"[{who}] {x['origin']} to {x['dest']} {x['depart']} ({x['price']} $, -{x['pct']} %): {verdict}")
    return {"lines": lines, "confirmed": ok, "checked": len(lines)}


# ------------------------------------------------------------------ signals
def cmd_signals(a, s: Settings) -> int:
    """Run only the deal-site agent (one site or all) and print the leads it found."""
    from .browser import Browser
    from .signals import SignalReader
    store = Store(s.db_path)
    llm = _llm(s, store)
    with Browser(s) as b:
        reader = SignalReader(llm, local_today(utc_now()), b)
        sites = [x for x in C.SIGNAL_SITES if not a.site or x["source"].lower() == a.site.lower()]
        for site in sites:
            t0 = time.time()
            reader.texts, reader.fetches, reader.home = {}, 0, set()
            sigs = reader.read_site(site)
            print(f"\n{site['source']}: {len(sigs)} leads in {time.time() - t0:.0f} s")
            for x in sigs:
                print(f"  {x.origin} -> {x.place}: {x.price} $, {x.airline or '?'}, published {x.published}, "
                      f"dates {x.pairs}")
    return 0


# ------------------------------------------------------------------ page
def cmd_page(a, s: Settings) -> int:
    """Save what the agent sees on a deal-site page (plain HTML and rendered) to data/debug/."""
    import json as _json
    from .browser import Browser
    from .signals import SignalReader
    d = s.data_dir / "debug"
    d.mkdir(parents=True, exist_ok=True)
    with Browser(s) as b:
        r = SignalReader(None, local_today(utc_now()), b)
        for n, url in enumerate(a.urls, 1):
            for kind, get in (("static", r._get_static), ("rendered", r._get_rendered)):
                r.last_status = None
                page = get(url)
                if page is None:
                    print(f"{kind}: nothing read (HTTP status {r.last_status})")
                    continue
                path = d / f"page-{n}-{kind}.txt"
                path.write_text(f"{page['url']}\n\nPRICE LINES\n" + "\n".join(page["price_lines"]) +
                                "\n\nDATE LINES\n" + "\n".join(page.get("date_lines", [])) +
                                "\n\nLINKS\n" + _json.dumps(page["links"], ensure_ascii=False, indent=1) +
                                "\n\nTEXT\n" + page["text"], encoding="utf-8")
                print(f"{kind}: {page['url']}, {len(page['text'])} chars, {len(page['price_lines'])} price lines, "
                      f"{len(page.get('date_lines', []))} date lines, {len(page['links'])} links -> {path}")
    return 0


# ------------------------------------------------------------------ doctor
def _access_checks(s: Settings, check) -> None:
    from .publish import can_push
    for repo in dict.fromkeys([s.reports_repo, s.site_repo]):
        check(f"GitHub token on {repo}", lambda repo=repo: can_push(s.git_token, repo))
    if s.brevo_api_key:
        def brevo():
            import httpx
            r = httpx.get("https://api.brevo.com/v3/account", headers={"api-key": s.brevo_api_key}, timeout=20)
            return r.status_code == 200, f"Brevo key {'accepted' if r.status_code == 200 else f'refused (HTTP {r.status_code})'}, sender {s.email_from or 'EMAIL_FROM missing'}"
        check("Brevo (emails over HTTPS)", brevo)
    elif s.smtp_user:
        import smtplib, ssl
        def smtp():
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ssl.create_default_context(), timeout=30) as m:
                m.login(s.smtp_user, s.smtp_password)
            return True, f"login {s.smtp_user} (nothing sent)"
        check("SMTP", smtp)


def cmd_mail(a, s: Settings) -> int:
    """--test: one short email to Uriel only. --day: send again the alert emails of that run."""
    from . import config as C, notify
    if a.test:
        mails = [(C.EMAIL_URIEL, "Radar Vols Montréal : test d'envoi",
                  "Test d'envoi du Radar. Si tu lis ceci, les courriels fonctionnent.")]
    else:
        d = s.run_dir(a.day) / "emails"
        mails = []
        for f in sorted(d.glob("*.txt")) if d.exists() else []:
            head, body = f.read_text(encoding="utf-8").split("\n\n", 1)
            h = dict(line.split(": ", 1) for line in head.splitlines())
            mails.append((h["To"], h["Subject"], body.rstrip("\n")))
        if not mails:
            print(f"no saved email in {d}")
            return 1
    problems = notify.send(s, mails)
    for to, subj, _ in mails:
        bad = [p for p in problems if to in p]
        print(("NOT SENT " + bad[0]) if bad else f"sent to {to}: {subj}")
    return 1 if problems else 0


def cmd_live_check(a, s: Settings) -> int:
    """Quick check before going live: keys and settings, without opening Google or the model.
    Never prints a secret."""
    results = []

    def check(name, fn):
        try:
            ok, info = fn()
        except Exception as e:
            ok, info = False, str(e).replace(s.git_token or "\0", "***").replace(s.smtp_password or "\0", "***")[:200]
        results.append((ok, name, info))
        print(f"{'OK ' if ok else 'BAD'} {name}: {info}")

    check("RADAR_MODE", lambda: (s.mode in ("shadow", "live"), s.mode))
    check("GIT_TOKEN", lambda: (bool(s.git_token), "set" if s.git_token else "empty"))
    check("email settings", lambda: (bool((s.brevo_api_key and s.email_from) or (s.smtp_user and s.smtp_password)),
          f"Brevo, sender {s.email_from}" if s.brevo_api_key else
          f"SMTP {s.smtp_user or 'no user'}, password {'set' if s.smtp_password else 'empty'}"))
    _access_checks(s, check)
    bad = [n for ok, n, _ in results if not ok]
    print("\nReady for live mode." if not bad else f"\nTo fix: {', '.join(bad)}")
    return 1 if bad else 0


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
        print(f"{'✔' if ok else '✘'} {name}: {info} ({time.time() - t0:.0f} s)", flush=True)

    store = Store(":memory:")
    llm = _llm(s, store, wait=a.wait)

    def llm_json():
        from .geo import Geo
        g = Geo(store, llm).resolve(["Archipel de Santorin", "Reykjavík", "Cracovie"])
        return len(g) == 3, ", ".join(f"{k} -> {v['iata']}" for k, v in g.items()) or "no answer"
    check("local model (constrained JSON)", llm_json)

    def llm_tools():
        tools = {"add": ({"description": "add two numbers", "parameters": {"type": "object", "properties": {
            "a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]}}, lambda a, b: a + b),
                 "answer": ({"description": "final answer", "parameters": {"type": "object", "properties": {
                     "value": {"type": "integer"}}, "required": ["value"]}}, lambda value: value)}
        v = llm.run_tools([{"role": "user", "content": "Compute 1234 + 4321 with the add tool, then give the "
                                                       "result with answer."}], tools, "doctor", "answer", 6)
        return v == 5555, f"answer {v}"
    check("local model (tool calls)", llm_tools)

    today = local_today(utc_now())
    with Browser(s) as b:
        def explore():
            p = parse_explore(b.run(C.EXPLORE_URL.format(origin="YUL", region="Europe"), "explore"))
            return len(p.rows) > 5, f"'{p.title}', {len(p.rows)} destinations"
        check("Google Flights Explorer", explore)

        def gf():
            dep = today + timedelta(days=40)
            from .flights import add_itinerary_price
            fc = parse_flight_check(b.run(flights_url("YUL", "LIS", dep.isoformat(),
                                                      (dep + timedelta(days=7)).isoformat()), "flight_check"))
            add_itinerary_price(b, fc)
            info = (f"'{fc.title}', price {fc.price} (from {fc.price_source}), "
                    f"{fc.below_usual} $CA below usual, numbers {fc.numbers()}")
            if not fc.price or not fc.trend or fc.price_source != "page":
                info += f"; page saved to {b.save_debug('flight_check')} (and .png)"
            return bool(fc.price), info
        check("Google Flights (flight check)", gf)

        def gh():
            p = plan(today, C.HOTEL_CITIES[10:11])[0]
            sc = parse_hotel_scan(b.run(p.url, "hotel_scan"))
            return sc.filter_on and sc.offers > 0, f"{sc.city} | {sc.shown_dates} | offers={sc.offers} | read={sc.read}"
        check("Google Hotels", gh)

    for site in C.SIGNAL_SITES:
        check(f"deal site {site['source']}", lambda site=site: (lambda r: (r.status_code == 200, f"HTTP {r.status_code}"))(
            httpx.get(site["url"], timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})))
    check("production data.json", lambda: (lambda d: (bool(d.get("deals")),
          f"{len(d['deals'])} flights, last run {d['meta'].get('lastRunAt')}"))(dataset.fetch_reference()))
    if s.git_token:
        _access_checks(s, check)
    bad = [n for ok, n, _ in results if not ok]
    print("\nAll good." if not bad else f"\nTo fix: {', '.join(bad)}")
    return 1 if bad else 0


def load_dotenv(path: Path) -> None:
    """Read .env (KEY=value) without overwriting variables that are already set."""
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
    p = argparse.ArgumentParser(prog="radar", description="Radar Vols agent (open source)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="full run")
    r.add_argument("--mode", choices=["shadow", "live"])
    r.add_argument("--only", choices=["all", "flights", "hotels"], default="all")
    r.add_argument("--quick", action="store_true", help="quick test (2 Explorer pages, 2 cities)")
    r.add_argument("--no-llm", action="store_true", help="no model (place cache only, no deal-site leads)")
    sub.add_parser("sync", help="import the state published by the production agent")
    g = sub.add_parser("signals", help="run only the deal-site agent and print its leads")
    g.add_argument("--site", help="YULdeals, YOWdeals or Flytrippers (default: all three)")
    pg = sub.add_parser("page", help="save what the agent sees on a deal-site page (data/debug/)")
    pg.add_argument("urls", nargs="+")
    c = sub.add_parser("compare", help="shadow mode report")
    c.add_argument("--date")
    c.add_argument("--reference", help="production data.json (downloaded if not given)")
    c.add_argument("--recheck", action="store_true", help="check the differences again on Google Flights")
    c.add_argument("--push", action="store_true", help="publish the report to the agent repository")
    c.add_argument("--force", action="store_true")
    d = sub.add_parser("doctor", help="check the model, Google, the deal sites and the access keys")
    d.add_argument("--wait", type=int, default=60, help="seconds to wait for the model")
    sub.add_parser("live-check", help="check the keys needed for live mode (fast, prints no secret)")
    m = sub.add_parser("mail", help="send a test email to Uriel, or send again the emails of a run")
    mg = m.add_mutually_exclusive_group(required=True)
    mg.add_argument("--test", action="store_true", help="one short email to Uriel only")
    mg.add_argument("--day", help="YYYY-MM-DD: send again that run's alert emails (Stella and Uriel)")
    a = p.parse_args(argv)
    load_dotenv(Path(".env"))
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for name in ("httpx", "httpx2", "httpcore", "openai"):
        logging.getLogger(name).setLevel(logging.WARNING)
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return {"run": cmd_run, "sync": cmd_sync, "compare": cmd_compare, "doctor": cmd_doctor,
            "signals": cmd_signals, "page": cmd_page, "live-check": cmd_live_check, "mail": cmd_mail}[a.cmd](a, s)


if __name__ == "__main__":
    sys.exit(main())
