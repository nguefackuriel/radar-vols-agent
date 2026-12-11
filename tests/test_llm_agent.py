"""Model client and tool-calling agent, against a fake OpenAI-compatible server (like vLLM).

Checks the exact request format (no thinking, constrained JSON, tools), the tool loop,
self-correction after the validator refuses a lead, and context compaction."""
import json
from datetime import date

import httpx

from radar.geo import Geo
from radar.llm import LLM
from radar.signals import SignalReader
from radar.store import Store


class FakeVLLM:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen"}]})
        body = json.loads(request.content)
        self.requests.append(body)
        step = self.script.pop(0)
        msg = {"role": "assistant", "content": step.get("content", "")}
        calls = step.get("calls") or ([(step["tool"], step.get("args", {}))] if "tool" in step else [])
        if calls:
            msg["tool_calls"] = [{"id": f"call{len(self.requests)}-{k}", "type": "function",
                                  "function": {"name": n, "arguments": json.dumps(a)}}
                                 for k, (n, a) in enumerate(calls)]
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "qwen",
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}})


def make_llm(script, store=None, backend="vllm"):
    fake = FakeVLLM(script)
    client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    return LLM("http://vllm:8000/v1", "qwen", store=store or Store(":memory:"), http_client=client,
               backend=backend), fake


def test_json_mode_request_format_and_logging():
    store = Store(":memory:")
    llm, fake = make_llm([{"content": json.dumps({"items": [{"name": "Archipel de Santorin", "iata": "JTR"}]})}], store)
    out = Geo(store, llm).resolve(["Archipel de Santorin"])
    assert out["Archipel de Santorin"]["iata"] == "JTR"
    body = fake.requests[0]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["type"] == "json_schema" and body["temperature"] == 0.0
    assert store.llm_stats(0) == {"calls": 1, "ok": 1, "prompt_tokens": 100, "completion_tokens": 10,
                                  "seconds": 0}


HOME = """<html><body><nav>menu</nav><main>
<article><a href="/2026/12/montreal-lisbon-459/">Montreal to Lisbon, Portugal: $459 roundtrip (nonstop)</a>
<time>December 7, 2026</time></article>
<article><a href="/2026/11/montreal-tokyo-old/">Montreal to Tokyo, Japan: $699 roundtrip</a>
<time>November 20, 2026</time></article></main></body></html>"""
ARTICLE = """<html><body><h1>Montreal to Lisbon, Portugal: $459 roundtrip (nonstop)</h1>
<p>Posted December 7, 2026. Air Transat has nonstop flights from Montreal to Lisbon for $459 CAD roundtrip,
including taxes. Availability: February 2027.</p>""" + "<p>Travel details and tips.</p>" * 60 + "</body></html>"


def site_client():
    def handler(req: httpx.Request):
        if req.url.path == "/":
            return httpx.Response(200, text=HOME + "<!--" + "x" * 2000 + "-->")
        if "lisbon" in req.url.path:
            return httpx.Response(200, text=ARTICLE)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_signal_agent_loop_with_self_correction_and_compaction():
    art = "https://www.yuldeals.com/2026/12/montreal-lisbon-459/"
    script = [
        {"tool": "fetch_page", "args": {"url": "https://www.yuldeals.com/"}},
        {"tool": "fetch_page", "args": {"url": art}},
        {"tool": "record_signal", "args": {"origin": "YUL", "destination": "Lisbonne", "price": 399,
                                           "airline": "Air Transat", "published": "2026-12-07", "article": art,
                                           "months": ["2027-02"]}},
        {"tool": "record_signal", "args": {"origin": "YUL", "destination": "Lisbonne", "price": 459,
                                           "airline": "Air Transat", "published": "2026-12-07", "article": art,
                                           "months": ["2027-02"]}},
        {"tool": "fetch_page", "args": {"url": "https://evil.example.com/steal"}},
        {"tool": "finish", "args": {}},
    ]
    llm, fake = make_llm(script)
    reader = SignalReader(llm, date(2026, 12, 8), http=site_client())
    sigs = reader.read_site({"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"})
    assert len(sigs) == 1
    s = sigs[0]
    assert (s.origin, s.destination, s.price, s.airline) == ("YUL", "Lisbonne", 459, "Air Transat")
    assert s.pairs == [("2027-02-09", "2027-02-16"), ("2027-02-23", "2027-03-02")]
    # requests: tools declared, thinking turned off
    assert {t["function"]["name"] for t in fake.requests[0]["tools"]} == {"fetch_page", "record_signal", "finish"}
    assert fake.requests[0]["chat_template_kwargs"] == {"enable_thinking": False}
    # the validator refusal (made-up price) goes back to the model
    refusal = [m for m in fake.requests[3]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "399" in refusal and "is not in the article" in refusal
    # compaction: the home page (list of articles) always stays; older article pages are removed
    tool_msgs = [m["content"] for m in fake.requests[2]["messages"] if m["role"] == "tool"]
    assert "montreal-lisbon-459" in tool_msgs[0] and "Air Transat" in tool_msgs[1]
    tool_msgs = [m["content"] for m in fake.requests[5]["messages"] if m["role"] == "tool"]
    assert "montreal-lisbon-459" in tool_msgs[0] and "Air Transat" in tool_msgs[1]   # last 3 turns stay
    # domain not allowed
    last = [m for m in fake.requests[5]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "domain not allowed" in last


def test_ollama_backend_request_format():
    """Ollama (Turing GPU): thinking turned off with reasoning_effort, no tool_choice."""
    store = Store(":memory:")
    llm, fake = make_llm([{"content": json.dumps({"items": [{"name": "Reykjavík", "iata": "KEF"}]})},
                          {"tool": "answer", "args": {"value": 3}}], store, backend="ollama")
    assert Geo(store, llm).resolve(["Reykjavík"])["Reykjavík"]["iata"] == "KEF"
    assert fake.requests[0]["reasoning_effort"] == "none" and "chat_template_kwargs" not in fake.requests[0]
    tools = {"answer": ({"description": "answer", "parameters": {"type": "object", "properties": {
        "value": {"type": "integer"}}}}, lambda value: value)}
    assert llm.run_tools([{"role": "user", "content": "1+2"}], tools, "t", "answer") == 3
    assert "tool_choice" not in fake.requests[1] and fake.requests[1]["reasoning_effort"] == "none"


def test_signal_agent_cannot_loop_on_pages():
    """A model that keeps reading the home page gets a short note and stops at the step limit."""
    script = [{"tool": "fetch_page", "args": {"url": "https://www.yuldeals.com/"}}] * 40
    llm, fake = make_llm(script)
    reader = SignalReader(llm, date(2026, 12, 8), http=site_client())
    sigs = reader.read_site({"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"})
    assert sigs == [] and len(fake.requests) == 30
    last = [m for m in fake.requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "home page already shown above" in last           # no new copy of the page each time


def test_pages_read_in_one_turn_all_stay_visible():
    """The model opens 3 articles at once: the next request still shows all 3 in full."""
    urls = ["https://www.yuldeals.com/2026/12/montreal-lisbon-459/"] * 3
    script = [{"tool": "fetch_page", "args": {"url": "https://www.yuldeals.com/"}},
              {"calls": [("fetch_page", {"url": u + f"?p={k}"}) for k, u in enumerate(urls)]},
              {"tool": "finish", "args": {}}]
    llm, fake = make_llm(script)
    reader = SignalReader(llm, date(2026, 12, 8), http=site_client())
    reader.read_site({"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"})
    tool_msgs = [m["content"] for m in fake.requests[2]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 4 and not any(t.startswith("[page already read") for t in tool_msgs)


def test_price_is_checked_in_the_cited_article():
    r = SignalReader(llm=None, today=date(2026, 12, 8), http=object())
    r.texts = {"https://a/x": "Montreal to Valencia for $644 roundtrip", "https://a/y": "Other deal $553"}
    site = {"source": "YULdeals", "origin": "YUL", "url": "https://a/"}
    base = {"origin": "YUL", "destination": "Valencia", "published": "2026-12-07", "months": ["2027-02"]}
    ok, err = r._check({**base, "price": 644, "article": "https://a/x"}, site)
    assert ok and not err
    _, err = r._check({**base, "price": 553, "article": "https://a/x"}, site)
    assert "not in the article" in err


def test_deal_list_far_down_the_page_is_seen():
    """Like the Flytrippers home page: long intro and many links, the deals come last."""
    from radar.signals import html_to_page
    intro = "".join(f"<p>Travel tip number {i}: how to save on flights and hotels this winter.</p>" for i in range(150))
    blog = "".join(f'<a href="/fr/blog/post-{i}/">Travel blog post number {i} about trips</a>' for i in range(60))
    deals = "".join(f'<a href="/fr/deals/vol-pas-cher-montreal-a-{c}/">Vols aller-retour Montréal - {c} pour {p}$</a>'
                    for c, p in [("aruba", 433), ("tunis", 744), ("miami", 442)])
    page = html_to_page("https://flytrippers.com/fr/?city=MTL", f"<html><body>{intro}{blog}{deals}</body></html>")
    assert page["text"].find("aruba") > 8000                         # beyond the text sent to the model
    assert page["price_lines"][0] == "Vols aller-retour Montréal - aruba pour 433$"
    assert page["links"][0]["url"].endswith("/fr/deals/vol-pas-cher-montreal-a-aruba/")


def test_departure_from_the_article_address():
    from radar.signals import article_origin
    assert article_origin("https://flytrippers.com/fr/deals/vol-pas-cher-quebec-a-st-martin-saint-martin/") == "YQB"
    assert article_origin("https://yuldeals.com/montreal-to-valencia-spain-644-roundtrip") == "YUL"
    assert article_origin("https://flytrippers.com/fr/?city=MTL") is None
    r = SignalReader(llm=None, today=date(2026, 12, 8), http=object())
    art = "https://flytrippers.com/fr/deals/vol-pas-cher-quebec-a-st-martin-saint-martin/"
    r.texts = {art: "Vols aller-retour Québec - St-Martin pour 512$"}
    site = {"source": "Flytrippers", "origin": "YUL", "url": "https://flytrippers.com/fr/aubaines-vols/montreal/"}
    _, err = r._check({"origin": "YUL", "destination": "St-Martin", "price": 512, "published": "2026-12-07",
                       "article": art, "months": ["2027-02"]}, site)
    assert "departures from Québec (YQB)" in err
    ok, err = r._check({"origin": "YQB", "destination": "St-Martin", "price": 512, "published": "2026-12-07",
                        "article": art, "months": ["2027-02"]}, site)
    assert ok and ok.origin == "YQB"


def test_agent_stops_after_repeated_refusals():
    """The model keeps sending the same wrong lead: refused once, then 'already refused', then stop."""
    bad = {"origin": "YUL", "destination": "Lisbonne", "price": 111, "published": "2026-12-07",
           "article": "https://www.yuldeals.com/", "months": ["2027-02"]}
    script = [{"tool": "fetch_page", "args": {"url": "https://www.yuldeals.com/"}}] + \
             [{"tool": "record_signal", "args": bad}] * 20
    llm, fake = make_llm(script)
    reader = SignalReader(llm, date(2026, 12, 8), http=site_client())
    sigs = reader.read_site({"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"})
    assert sigs == [] and len(fake.requests) == 6               # 1 page, 1 refusal, 4 repeats, then stop
    notes = [m["content"] for m in fake.requests[-1]["messages"] if m["role"] == "tool"]
    assert "already refused" in notes[-1]


def test_flytrippers_plain_vs_rendered_home():
    """Plain HTML: world deals in US$ and points deals. Rendered: Montreal deals in CAD, which win."""
    from radar.signals import deal_links, html_to_page
    plain = html_to_page("https://flytrippers.com/fr/?city=MTL", (
        '<a href="/fr/deals/vol-pas-cher-quebec-a-st-martin-saint-martin/">Quebec → St-Martin, Saint-Martin Janvier '
        '8 décembre 2026 278 US$ ou 27 800 points simples</a>'
        '<a href="/fr/deals-points/vol-pas-cher-montreal-a-zurich-suisse/">Zurich Suisse ⇆ Montréal 60k + 90$ taxes</a>'
        '<p>Promotion de référencement Chexy: Boni extrêmement généreux de 1150$</p><p>905$</p>'))
    rendered = html_to_page("https://flytrippers.com/fr/?city=MTL", (
        '<a href="/fr/deals/vol-pas-cher-montreal-a-lisbonne-portugal/">Lisbonne, Portugal Janvier à Février '
        '8 décembre 2026 531 $ ou 53 100 points simples</a>'
        '<a href="/fr/deals/vol-pas-cher-montreal-a-alger-algerie/">Alger, Algérie Janvier à Mars 8 décembre 2026 '
        '732 $ ou 73 200 points simples</a><p>389</p><p>$</p>'))
    assert deal_links(plain) == 0 and not any("deals-points" in l["url"] for l in plain["links"])
    assert "905$" not in plain["price_lines"]
    assert deal_links(rendered) == 2
    assert rendered["links"][0]["url"].endswith("vol-pas-cher-montreal-a-lisbonne-portugal/")


def test_context_stays_under_budget_when_many_pages_are_open():
    """8 articles opened in two turns (like Flytrippers): the pages sent stay under the size budget."""
    from radar.signals import CONTEXT_CHARS
    art = "https://www.yuldeals.com/2026/12/montreal-lisbon-459/"
    script = [{"tool": "fetch_page", "args": {"url": "https://www.yuldeals.com/"}},
              {"calls": [("fetch_page", {"url": f"{art}?a={k}"}) for k in range(4)]},
              {"calls": [("fetch_page", {"url": f"{art}?b={k}"}) for k in range(4)]},
              {"tool": "finish", "args": {}}]
    llm, fake = make_llm(script)
    reader = SignalReader(llm, date(2026, 12, 8), http=site_client())
    reader.read_site({"source": "YULdeals", "origin": "YUL", "url": "https://www.yuldeals.com/"})
    for req in fake.requests:
        pages = [m["content"] for m in req["messages"] if m["role"] == "tool" and not m["content"].startswith("[page")]
        assert sum(map(len, pages)) <= CONTEXT_CHARS
    last = [m["content"] for m in fake.requests[-1]["messages"] if m["role"] == "tool"]
    assert "montreal-lisbon-459" in last[0]                       # home page kept


def test_lead_keeps_country_to_find_the_right_airport():
    """'Sydney' on Flytrippers Montreal is Sydney, Nouvelle-Écosse (YQY), not Sydney, Australia."""
    r = SignalReader(llm=None, today=date(2026, 12, 8), http=object())
    art = "https://flytrippers.com/fr/deals/vol-pas-cher-montreal-a-sydney-nouvelle-ecosse/"
    r.texts = {art: "Sydney, Nouvelle-Écosse 474 $ Janvier à Avril"}
    site = {"source": "Flytrippers", "origin": "YUL", "url": "https://flytrippers.com/fr/aubaines-vols/montreal/"}
    ok, err = r._check({"origin": "YUL", "destination": "Sydney", "country": "Nouvelle-Écosse", "price": 474,
                        "published": "2026-12-08", "article": art, "months": ["2027-02"]}, site)
    assert not err and ok.place == "Sydney, Nouvelle-Écosse"


def test_article_page_keeps_title_and_gives_date_lines():
    from radar.signals import html_to_page
    html = ("<html><body><header><nav>Home Deals About</nav>Site menu $5 off today</header>"
            "<article><header><h1>Montreal to Lisbon, Porto or Faro, Portugal - $499 to $588 roundtrip</h1></header>"
            "<p>TAP Portugal has cheap flights this winter.</p><p>Travel dates: January to March 2027</p>"
            "<p>You may find them on Google Flights.</p></article></body></html>")
    page = html_to_page("https://yuldeals.com/montreal-to-lisbon", html)
    assert any("$499 to $588" in l for l in page["price_lines"])
    assert "Site menu" not in page["text"]
    assert page["date_lines"] == ["Travel dates: January to March 2027"]


def test_guessed_address_gets_not_found():
    import httpx
    from radar.signals import SignalReader

    def handler(req):
        return httpx.Response(404, text="<html><body>Page not found</body></html>" + " " * 3000)

    r = SignalReader(llm=None, today=date(2026, 12, 8), http=httpx.Client(transport=httpx.MockTransport(handler)))
    r.texts = {"https://yuldeals.com/": "home"}           # home already read
    out = r.fetch("https://yuldeals.com/montreal-to-lisbon-porto-faro-portugal-499-588-roundtrip")
    assert "page not found (404)" in out["error"] and "Do not guess" in out["error"]


def test_sitemap_gives_newest_articles_as_links():
    from radar.signals import html_to_page
    xml = ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           '<url><loc>https://yuldeals.com/montreal-to-recife-brazil-645-roundtrip</loc><lastmod>2026-11-13</lastmod></url>'
           '<url><loc>https://yuldeals.com/montreal-to-faro-portugal-584-roundtrip</loc><lastmod>2026-12-09T10:00:00Z</lastmod></url>'
           '<url><loc>https://other.com/x</loc><lastmod>2026-12-10</lastmod></url></urlset>')
    page = html_to_page("https://yuldeals.com/sitemap.xml", xml)
    assert [l["url"] for l in page["links"]] == ["https://yuldeals.com/montreal-to-faro-portugal-584-roundtrip",
                                                 "https://yuldeals.com/montreal-to-recife-brazil-645-roundtrip"]
    assert page["links"][0]["title"] == "montreal to faro portugal 584 roundtrip (2026-12-09)"
    assert "584" in page["price_lines"][0]


def test_lead_without_any_date_is_kept():
    from radar.signals import SignalReader
    r = SignalReader(llm=None, today=date(2026, 12, 11), http=object())
    r.texts = {"https://yuldeals.com/": "Montreal to Lisbon, Porto or Faro $499 to $588, Faro $584"}
    r.home = {"https://yuldeals.com"}
    site = {"source": "YULdeals", "origin": "YUL"}
    sig, why = r._check({"origin": "YUL", "destination": "Faro", "price": 584, "published": "2026-12-09",
                         "article": "https://yuldeals.com/"}, site)
    assert sig is not None and sig.pairs == [] and why == ""
    sig, why = r._check({"origin": "YUL", "destination": "Faro", "price": 584, "published": "2026-12-09",
                         "article": "https://yuldeals.com/", "months": ["2026-01"]}, site)
    assert sig is not None and sig.pairs == []          # past month: kept, Explorer dates will be used


def test_months_keep_only_those_to_come():
    from radar.signals import SignalReader
    r = SignalReader(llm=None, today=date(2026, 12, 11), http=object())
    r.texts = {"https://yuldeals.com/": "Montreal to Faro $584"}
    r.home = {"https://yuldeals.com"}
    sig, _ = r._check({"origin": "YUL", "destination": "Faro", "price": 584, "published": "2026-12-09",
                       "article": "https://yuldeals.com/",
                       "months": ["2026-09", "2026-10", "2026-12", "2027-01", "2027-02", "2027-04"]},
                      {"source": "YULdeals", "origin": "YUL"})
    assert sig.pairs == [("2026-12-22", "2026-12-29"), ("2027-01-12", "2027-01-19")]
    assert sig.months == ["2026-12", "2027-01", "2027-02", "2027-04"]
