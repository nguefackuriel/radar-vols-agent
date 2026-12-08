"""Client for the local model (OpenAI-compatible API): constrained JSON output and a
tool-calling loop. Every call is logged (time, tokens) in SQLite.

Two servers are supported, with the same calls:
- vLLM (Ampere GPU or newer, FP8 weights);
- Ollama (any NVIDIA GPU, including Turing such as the Quadro RTX 8000, 4-bit GGUF weights).
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable

import httpx
from openai import BadRequestError, OpenAI
from pydantic import BaseModel, ValidationError

log = logging.getLogger("radar.llm")

# Qwen3.x with thinking turned off; temperature 0 for extraction.
NO_THINK = {
    "vllm": {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}, "top_k": 20}},
    "ollama": {"reasoning_effort": "none"},
}


class AgentStop(Exception):
    """A tool raises this to end the agent loop early; `value` is returned as the result."""

    def __init__(self, value: Any = None, reason: str = ""):
        super().__init__(reason)
        self.value, self.reason = value, reason


class LLM:
    def __init__(self, base_url: str, model: str, api_key: str = "local", store=None, wait_s: int = 0,
                 http_client: httpx.Client | None = None, backend: str = "vllm"):
        self.base_url, self.model, self.store = base_url.rstrip("/"), model, store
        self.backend = backend if backend in NO_THINK else "vllm"
        self.opts = NO_THINK[self.backend]
        self.http = http_client or httpx.Client(timeout=10)
        self.client = OpenAI(base_url=self.base_url, api_key=api_key, timeout=180, max_retries=1,
                             http_client=http_client)
        self.wait_s = wait_s
        self._ready: bool | None = None

    # ------------------------------------------------------------ availability
    def ready(self) -> bool:
        """Wait until the model server answers (it may start while the scan runs)."""
        if self._ready is not None:
            return self._ready
        deadline = time.time() + self.wait_s
        while True:
            try:
                r = self.http.get(f"{self.base_url}/models")
                if r.status_code == 200 and r.json().get("data"):
                    names = [m["id"] for m in r.json()["data"]]
                    if self.model not in names and f"{self.model}:latest" in names:
                        self.model = f"{self.model}:latest"          # Ollama adds a :latest tag
                    if self.model not in names:
                        log.warning("model %s not found, using %s", self.model, names[0])
                        self.model = names[0]
                    self._ready = True
                    return True
            except (httpx.HTTPError, ValueError):
                pass
            if time.time() >= deadline:
                log.error("the model server does not answer (%s)", self.base_url)
                self._ready = False
                return False
            time.sleep(10)

    def _log(self, purpose: str, ok: bool, t0: float, usage=None, note: str = "") -> None:
        if self.store is not None:
            self.store.log_llm(purpose, self.model, ok, int((time.time() - t0) * 1000),
                               getattr(usage, "prompt_tokens", 0) or 0,
                               getattr(usage, "completion_tokens", 0) or 0, note)

    # ------------------------------------------------------------ JSON contraint
    def json(self, messages: list[dict], schema: type[BaseModel], purpose: str,
             temperature: float = 0.0, max_tokens: int = 4096) -> BaseModel | None:
        if not self.ready():
            return None
        t0 = time.time()
        fmt = {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}
        try:
            try:
                r = self.client.chat.completions.create(
                    model=self.model, messages=messages, temperature=temperature, top_p=0.8,
                    max_tokens=max_tokens, response_format=fmt, **self.opts)
            except BadRequestError:
                # server without JSON schema support: plain JSON mode, schema given in the prompt
                hint = {"role": "system", "content": "Answer with JSON that follows this schema: "
                                                    + json.dumps(schema.model_json_schema(), ensure_ascii=False)}
                r = self.client.chat.completions.create(
                    model=self.model, messages=[hint, *messages], temperature=temperature, top_p=0.8,
                    max_tokens=max_tokens, response_format={"type": "json_object"}, **self.opts)
            text = r.choices[0].message.content or ""
            obj = schema.model_validate_json(_strip_fences(text))
            self._log(purpose, True, t0, r.usage)
            return obj
        except (ValidationError, ValueError) as e:
            self._log(purpose, False, t0, note=f"json invalide: {e}")
        except Exception as e:  # network, timeout, server
            self._log(purpose, False, t0, note=f"{type(e).__name__}: {e}")
            log.warning("model call failed (%s): %s", purpose, e)
        return None

    # ------------------------------------------------------------ tool-calling agent
    def run_tools(self, messages: list[dict], tools: dict[str, tuple[dict, Callable[..., Any]]],
                  purpose: str, stop_tool: str, max_steps: int = 14, temperature: float = 0.0,
                  compact: str | None = None, keep: int = 1, keep_first: bool = False,
                  budget_chars: int | None = None) -> Any:
        """ReAct loop: the model calls tools until it calls `stop_tool`, whose result is returned.

        `compact`: name of a bulky tool (page reading). The pages read in the last `keep` turns
        stay in full in the context (all pages of a turn: the model may open several at once);
        older ones are replaced by a short note. With `keep_first`, the first page (for example
        the home page that lists the articles) is never removed. With `budget_chars`, pages are kept
        from the newest back while their total size fits the budget (the context window is limited:
        an overflow makes the server drop the start of the conversation).
        Each step is logged on one line, so the agent's path can be read in the run log.
        """
        if not self.ready():
            return None
        specs = [{"type": "function", "function": {"name": n, **spec}} for n, (spec, _) in tools.items()]
        msgs = list(messages)
        turns: list[list[int]] = []        # message indexes of the pages read, one list per turn
        idle = 0
        for step in range(max_steps):
            pages = [i for t in turns for i in t]
            kept: set[int] = set()
            if keep_first and pages:
                kept.add(pages[0])
            if budget_chars:
                used = sum(len(msgs[i]["content"]) for i in kept)
                for i in reversed(pages):
                    if i in kept:
                        continue
                    if used + len(msgs[i]["content"]) > budget_chars:
                        break
                    kept.add(i)
                    used += len(msgs[i]["content"])
            elif keep:
                kept |= {i for t in turns[-keep:] for i in t}
            for i in pages:
                if i not in kept:
                    msgs[i]["content"] = "[page already read: content removed from context, useful facts already saved]"
            t0 = time.time()
            try:
                extra = {"tool_choice": "auto"} if self.backend == "vllm" else {}   # Ollama: implicit choice
                r = self.client.chat.completions.create(
                    model=self.model, messages=msgs, tools=specs, temperature=temperature, top_p=0.8,
                    max_tokens=4096, **extra, **self.opts)
            except Exception as e:
                self._log(purpose, False, t0, note=f"{type(e).__name__}: {e}")
                log.warning("agent %s: call failed: %s", purpose, e)
                return None
            self._log(purpose, True, t0, r.usage, note=f"step {step}")
            m = r.choices[0].message
            calls = m.tool_calls or []
            turn = {"role": "assistant", "content": m.content or ""}
            if calls:
                turn["tool_calls"] = [{"id": c.id, "type": "function",
                                       "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                      for c in calls]
            msgs.append(turn)
            if not calls:
                idle += 1
                log.info("agent %s step %d: no tool call, text: %s", purpose, step, _short(m.content, 200))
                if idle >= 3:
                    log.warning("agent %s: the model stopped calling tools", purpose)
                    return None
                msgs.append({"role": "user", "content": f"Keep using the tools, then finish with {stop_tool}."})
                continue
            idle = 0
            read_now: list[int] = []
            for c in calls:
                name = c.function.name
                try:
                    args = json.loads(c.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = None
                if name not in tools or args is None:
                    result = {"error": f"unknown tool or bad arguments: {name}"}
                else:
                    try:
                        result = tools[name][1](**args)
                    except TypeError as e:
                        result = {"error": f"bad arguments: {e}"}
                    except AgentStop as stop:
                        log.warning("agent %s stopped at step %d: %s", purpose, step, stop.reason)
                        return stop.value
                log.info("agent %s step %d: %s(%s) -> %s", purpose, step, name,
                         _short(json.dumps(args, ensure_ascii=False), 140), _short(_preview(result), 160))
                if name == stop_tool and args is not None:
                    if m.content:
                        log.info("agent %s finished, model text: %s", purpose, _short(m.content, 300))
                    return result
                if name == compact:
                    read_now.append(len(msgs))
                msgs.append({"role": "tool", "tool_call_id": c.id,
                             "content": result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)})
            if read_now:
                turns.append(read_now)
        log.warning("agent %s: step limit reached", purpose)
        return None


def _short(text, n: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n - 3] + "..."


def _preview(result) -> str:
    """Short view of a tool result for the log (page text is not printed)."""
    if isinstance(result, dict) and "text" in result:
        return (f"page {result.get('url', '')} ({len(result.get('text', ''))} chars, "
                f"{len(result.get('price_lines', []))} price lines, {len(result.get('links', []))} links)")
    if isinstance(result, list):
        return f"{len(result)} items"
    return json.dumps(result, ensure_ascii=False) if not isinstance(result, str) else result


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    return t.strip()
