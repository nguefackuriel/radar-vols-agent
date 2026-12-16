"""Agent orchestration with LangGraph: a state graph with one node per step.

  sync -> scan_flights -> read_signals -> select_flights -> verify_flights
       -> scan_hotels -> select_hotels -> verify_hotels -> update_db -> publish -> notify -> report

The local model is used in read_signals (tool-calling agent), select_flights (city -> airport)
and, as a fallback, in scan_flights (extraction repair). Everything else is deterministic
code: published prices are always read on Google, never generated.
"""
from __future__ import annotations

import json
import logging
import operator
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from . import config as C
from . import dataset, notify, rules, select
from .flights import FlightResult, scan_explore, verify_flight
from .geo import Geo
from .hotels import HotelResult, plan, scan_hotels, verify_hotel
from .publish import publish_site
from .signals import SignalReader
from .store import Store
from .util import iso, local_today, utc_now

log = logging.getLogger("radar.graph")


class State(TypedDict, total=False):
    explore_rows: list
    routes_scanned: int
    signals: list
    flight_cands: list
    flight_results: list[FlightResult]
    hotel_scans: list
    hotels_scanned: int
    hotel_cities: int
    hotel_cands: list
    hotel_results: list[HotelResult]
    flight_changes: Any
    hotel_changes: Any
    data_json: str
    publish_problem: str
    mail_problems: list[str]
    alert: str
    problems: Annotated[list[str], operator.add]


@dataclass
class Ctx:
    settings: Any
    store: Store
    browser: Any
    llm: Any
    now: datetime = field(default_factory=utc_now)
    only: str = "all"                 # all | flights | hotels
    explore_pages: dict | None = None  # for quick tests
    hotel_cities: list | None = None
    reference: dict | None = None      # starting data.json (shadow mode)
    signal_reader: Any = None
    limits: dict = field(default_factory=dict)   # smaller caps for quick tests

    @property
    def today(self) -> date:
        return local_today(self.now)

    @property
    def day(self) -> str:
        return self.today.isoformat()


def build(ctx: Ctx):
    s = ctx.settings
    geo = Geo(ctx.store, ctx.llm)
    want_f = ctx.only in ("all", "flights")
    want_h = ctx.only in ("all", "hotels")

    def sync(state: State) -> State:
        if s.mode == "shadow":
            if ctx.reference is not None:
                ref, where = ctx.reference, "given"
            else:
                ref, where = dataset.fetch_start_reference(ctx.day)
            (s.run_dir(ctx.day) / "start.json").write_text(dataset.dumps(ref), encoding="utf-8")
            ctx.store.replace_all(dataset.to_docs(ref))
            log.info("starting state copied from the production agent (%s, last run %s): %d flights, %d hotels",
                     where, ref.get("meta", {}).get("lastRunAt"),
                     len(ref.get("deals", [])), len(ref.get("hotels", [])))
        elif s.mode == "live" and ctx.reference is None:
            # The published page is the truth: if the backup agent published (this server was down),
            # start from its state; otherwise the page and the local database are the same.
            local = (ctx.store.get("meta", "status") or {}).get("lastRunAt", "")
            try:
                ref = dataset.fetch_reference()
                pub = ref.get("meta", {}).get("lastRunAt", "")
                (s.run_dir(ctx.day) / "start.json").write_text(dataset.dumps(ref), encoding="utf-8")
                if pub > local:
                    ctx.store.replace_all(dataset.to_docs(ref))
                    log.info("published state is newer (%s, local %s): starting from it", pub, local or "none")
                else:
                    log.info("starting from the local database (last run %s)", local)
            except Exception as e:                        # page unreachable: carry on with the local state
                log.warning("published state not read (%s): starting from the local database", e)
        n = geo.seed(list(ctx.store.all("deals").values()))
        if n:
            log.info("geo: learned %d city -> airport pairs from published data", n)
        return {"problems": []}

    def scan_flights(state: State) -> State:
        if not want_f:
            return {"explore_rows": [], "routes_scanned": 0}
        rows, problems = scan_explore(ctx.browser, ctx.llm, ctx.explore_pages)
        return {"explore_rows": rows, "routes_scanned": len(rows), "problems": problems}

    def read_signals(state: State) -> State:
        if not want_f or ctx.llm is None:
            return {"signals": []}
        reader = ctx.signal_reader or SignalReader(ctx.llm, ctx.today, ctx.browser)
        sigs, problems = reader.read_all()
        return {"signals": sigs, "problems": problems}

    def select_flights(state: State) -> State:
        if not want_f:
            return {"flight_cands": []}
        deals = ctx.store.all("deals")
        rows = state.get("explore_rows", [])
        hints = {r.city: r.region_page.replace("%20", " ") for r in rows if r.region_page != "anywhere"}
        g = geo.resolve([r.city for r in rows], hints)
        by_place = geo.resolve([x.place for x in state.get("signals", [])], source="llm-signal")
        sig_geo = {}
        for x in state.get("signals", []):              # deal sites write "Valencia", Google shows "Valence"
            info = by_place.get(x.place)
            if info:
                sig_geo[x.destination] = info
            fr = geo.name_for(info["iata"]) if info else None
            if fr and fr != x.destination:
                sig_geo[fr] = info
                x.destination = fr
        a = select.flight_rechecks(deals, ctx.now, ctx.today)
        b = select.flight_new(rows, g, state.get("signals", []), sig_geo, deals, ctx.today,
                              limit=ctx.limits.get("flights", C.FLIGHT_NEW_MAX))
        a = a[:ctx.limits.get("flight_rechecks", C.FLIGHT_RECHECK_MAX)]
        missing = len({r.city for r in rows} - set(g))
        problems = [f"{missing} Explorer cities with no airport found"] if missing else []
        log.info("flight candidates: %d to check again, %d new", len(a), len(b))
        routes = select.explain_routes(rows, g, deals, ctx.today, b)
        (s.run_dir(ctx.day) / "routes.json").write_text(json.dumps(routes, ensure_ascii=False, indent=1),
                                                         encoding="utf-8")
        return {"flight_cands": a + b, "problems": problems}

    def verify_flights(state: State) -> State:
        res = []
        for c in state.get("flight_cands", []):
            r = verify_flight(ctx.browser, c)
            if r.numbers:
                note = f"{r.numbers} (price from {r.check.price_source})"
            elif r.error:
                note = r.error
            else:
                note = f"not confirmed: {r.check.trend[:70] if r.check.trend else 'no trend sentence on the page'}"
            log.info("flight %s %s->%s %s: %s", c.kind, c.origin, c.dest, c.depart, note)
            res.append(r)
        return {"flight_results": res}

    def scan_hotels_node(state: State) -> State:
        if not want_h:
            return {"hotel_scans": [], "hotels_scanned": 0, "hotel_cities": 0}
        plans = plan(ctx.today, ctx.hotel_cities or C.HOTEL_CITIES)
        scans, problems = scan_hotels(ctx.browser, plans)
        return {"hotel_scans": scans, "hotels_scanned": sum(sc.offers for _, sc in scans),
                "hotel_cities": len(scans), "problems": problems}

    def select_hotels(state: State) -> State:
        if not want_h:
            return {"hotel_cands": []}
        hotels = ctx.store.all("hotels")
        a = select.hotel_rechecks(hotels, ctx.now, ctx.today)
        b = select.hotel_new(state.get("hotel_scans", []), hotels, ctx.today,
                             limit=ctx.limits.get("hotels", C.HOTEL_NEW_MAX))
        a = a[:ctx.limits.get("hotel_rechecks", C.HOTEL_RECHECK_MAX)]
        log.info("hotel candidates: %d to check again, %d new", len(a), len(b))
        return {"hotel_cands": a + b}

    def verify_hotels(state: State) -> State:
        res = []
        for c in state.get("hotel_cands", []):
            r = verify_hotel(ctx.browser, c)
            log.info("hotel %s %s (%s): %s", c.kind, c.name, c.city, f"{r.pct} %" if r.confirmed else r.reason)
            res.append(r)
        return {"hotel_results": res}

    def update_db(state: State) -> State:
        deals, hotels = ctx.store.all("deals"), ctx.store.all("hotels")
        fch = rules.apply_flights(deals, state.get("flight_results", []), ctx.now, ctx.today) if want_f else rules.Changes()
        hch = rules.apply_hotels(hotels, state.get("hotel_results", []), ctx.now, ctx.today) if want_h else rules.Changes()
        prev = ctx.store.get("meta", "status") or {}
        m = rules.meta(prev, ctx.now, state.get("routes_scanned", 0), fch, deals,
                       state.get("hotels_scanned", 0), state.get("hotel_cities", 0), hch, hotels)
        keep = ([] if want_h else ["hotelsLastRunAt", "hotelsScanned", "hotelsNew", "hotelCities"]) + \
               ([] if want_f else ["lastRunAt", "routesScanned", "dealsNew"])
        m.update({k: prev[k] for k in keep if k in prev})
        if s.mode == "live":
            m["publishedBy"] = "server"                   # the backup agent skips a day already published
        ctx.store.replace_all({"deals": deals, "hotels": hotels, "meta": {"status": m}})
        return {"flight_changes": fch, "hotel_changes": hch}

    def publish(state: State) -> State:
        data = dataset.build(ctx.store.all("deals"), ctx.store.all("hotels"),
                             ctx.store.get("meta", "status") or {}, ctx.now)
        text = dataset.dumps(data)
        (s.run_dir(ctx.day) / "data.json").write_text(text, encoding="utf-8")
        problem = ""
        if s.live:
            ok, problem = publish_site(s, text, ctx.now.strftime("%Y-%m-%d %H:%M UTC"))
        return {"data_json": text, "publish_problem": problem}

    def notify_node(state: State) -> State:
        fch, hch = state["flight_changes"], state["hotel_changes"]
        deals, hotels = ctx.store.all("deals"), ctx.store.all("hotels")
        mails = notify.emails(deals, fch.created, hotels, hch.created, ctx.now, fch.to_check,
                              (len(fch.expired), len(hch.expired)), state.get("publish_problem", ""))
        d = s.run_dir(ctx.day) / "emails"
        d.mkdir(exist_ok=True)
        for to, subj, body in mails:
            (d / f"{to.split('@')[0]}.txt").write_text(f"To: {to}\nSubject: {subj}\n\n{body}\n", encoding="utf-8")
        problems = notify.send(s, mails) if s.live else []
        return {"mail_problems": problems}

    def report(state: State) -> State:
        fch, hch = state["flight_changes"], state["hotel_changes"]
        deals, hotels = ctx.store.all("deals"), ctx.store.all("hotels")
        alert = notify.final_alert(deals, fch.created, hotels, hch.created, ctx.now, fch.to_check,
                                   (len(fch.expired), len(hch.expired)), state.get("routes_scanned", 0),
                                   state.get("hotels_scanned", 0), state.get("problems", []),
                                   state.get("mail_problems", []), state.get("publish_problem", ""), s.mode)
        run = {
            "date": ctx.day, "startedAt": iso(ctx.now), "mode": s.mode,
            "minutes": round((time.time() - ctx.now.timestamp()) / 60, 1),
            "routesScanned": state.get("routes_scanned", 0), "signals": [asdict(x) for x in state.get("signals", [])],
            "flightCandidates": len(state.get("flight_cands", [])), "hotelCandidates": len(state.get("hotel_cands", [])),
            "flights": {"new": fch.created, "updated": fch.updated, "expired": fch.expired, "toCheck": fch.to_check},
            "hotels": {"new": hch.created, "updated": hch.updated, "expired": hch.expired},
            "problems": state.get("problems", []),
            "llm": ctx.store.llm_stats(ctx.now.timestamp()),
        }
        d = s.run_dir(ctx.day)
        (d / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        (d / "alert.txt").write_text(alert + "\n", encoding="utf-8")
        return {"alert": alert}

    g = StateGraph(State)
    steps = [("sync", sync), ("scan_flights", scan_flights), ("read_signals", read_signals),
             ("select_flights", select_flights), ("verify_flights", verify_flights),
             ("scan_hotels", scan_hotels_node), ("select_hotels", select_hotels), ("verify_hotels", verify_hotels),
             ("update_db", update_db), ("publish", publish), ("notify", notify_node), ("report", report)]
    for name, fn in steps:
        g.add_node(name, fn)
    g.add_edge(START, steps[0][0])
    for (a, _), (b, _) in zip(steps, steps[1:]):
        g.add_edge(a, b)
    g.add_edge(steps[-1][0], END)
    return g.compile()


def run(ctx: Ctx) -> dict:
    graph = build(ctx)
    return graph.invoke({"problems": []}, {"recursion_limit": 50})
