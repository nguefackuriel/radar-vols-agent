"""Client du modèle et agent à outils, contre un faux serveur compatible OpenAI (comme vLLM).

Vérifie le format exact des requêtes (mode sans réflexion, JSON contraint, outils), la boucle
d'appels d'outils, l'auto-correction après un refus du validateur et la compaction du contexte."""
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
        if "tool" in step:
            msg["tool_calls"] = [{"id": f"call{len(self.requests)}", "type": "function",
                                  "function": {"name": step["tool"], "arguments": json.dumps(step.get("args", {}))}}]
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "qwen",
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if "tool" in step else "stop"}],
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
<article><a href="/2026/12/montreal-lisbon-459/">Montreal to Lisbon, Portugal – $459 roundtrip (nonstop)</a>
<time>December 7, 2026</time></article>
<article><a href="/2026/11/montreal-tokyo-old/">Montreal to Tokyo, Japan – $699 roundtrip</a>
<time>November 20, 2026</time></article></main></body></html>"""
ARTICLE = """<html><body><h1>Montreal to Lisbon, Portugal – $459 roundtrip (nonstop)</h1>
<p>Posted December 7, 2026. Air Transat has nonstop flights from Montreal to Lisbon for $459 CAD roundtrip,
including taxes. Availability: February 2027.</p>""" + "<p>Détails du voyage et conseils.</p>" * 60 + "</body></html>"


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
    # requêtes : outils déclarés, mode sans réflexion
    assert {t["function"]["name"] for t in fake.requests[0]["tools"]} == {"fetch_page", "record_signal", "finish"}
    assert fake.requests[0]["chat_template_kwargs"] == {"enable_thinking": False}
    # le refus du validateur (prix inventé) est renvoyé au modèle
    refusal = [m for m in fake.requests[3]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "399" in refusal and "n'apparaît dans aucune page" in refusal
    # compaction : la page d'accueil n'est plus dans le contexte une fois l'article lu
    tool_msgs = [m["content"] for m in fake.requests[2]["messages"] if m["role"] == "tool"]
    assert tool_msgs[0].startswith("[page déjà lue") and "Air Transat" in tool_msgs[1]
    # domaine non autorisé refusé
    last = [m for m in fake.requests[5]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "domaine non autorisé" in last


def test_ollama_backend_request_format():
    """Ollama (GPU Turing) : réflexion coupée par reasoning_effort, pas de tool_choice."""
    store = Store(":memory:")
    llm, fake = make_llm([{"content": json.dumps({"items": [{"name": "Reykjavík", "iata": "KEF"}]})},
                          {"tool": "answer", "args": {"value": 3}}], store, backend="ollama")
    assert Geo(store, llm).resolve(["Reykjavík"])["Reykjavík"]["iata"] == "KEF"
    assert fake.requests[0]["reasoning_effort"] == "none" and "chat_template_kwargs" not in fake.requests[0]
    tools = {"answer": ({"description": "réponse", "parameters": {"type": "object", "properties": {
        "value": {"type": "integer"}}}}, lambda value: value)}
    assert llm.run_tools([{"role": "user", "content": "1+2"}], tools, "t", "answer") == 3
    assert "tool_choice" not in fake.requests[1] and fake.requests[1]["reasoning_effort"] == "none"
