"""Client du modèle local (API compatible OpenAI) : sorties JSON contraintes et boucle
d'appels d'outils. Chaque appel est journalisé (durée, jetons) dans SQLite.

Deux serveurs possibles, mêmes appels :
- vLLM (GPU Ampere ou plus récent, poids FP8) ;
- Ollama (tout GPU NVIDIA, dont Turing comme la Quadro RTX 8000, poids GGUF 4 bits).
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

# Qwen3.x en mode sans réflexion ; température 0 pour l'extraction.
NO_THINK = {
    "vllm": {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}, "top_k": 20}},
    "ollama": {"reasoning_effort": "none"},
}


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

    # ------------------------------------------------------------ disponibilité
    def ready(self) -> bool:
        """Attend que le serveur du modèle réponde (il peut démarrer en parallèle du balayage)."""
        if self._ready is not None:
            return self._ready
        deadline = time.time() + self.wait_s
        while True:
            try:
                r = self.http.get(f"{self.base_url}/models")
                if r.status_code == 200 and r.json().get("data"):
                    names = [m["id"] for m in r.json()["data"]]
                    if self.model not in names:
                        log.warning("modèle %s absent, j'utilise %s", self.model, names[0])
                        self.model = names[0]
                    self._ready = True
                    return True
            except (httpx.HTTPError, ValueError):
                pass
            if time.time() >= deadline:
                log.error("le serveur du modèle ne répond pas (%s)", self.base_url)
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
                # serveur sans schéma JSON : mode JSON simple, le schéma est rappelé dans la consigne
                hint = {"role": "system", "content": "Réponds avec un JSON conforme à ce schéma : "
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
        except Exception as e:  # réseau, délai, serveur
            self._log(purpose, False, t0, note=f"{type(e).__name__}: {e}")
            log.warning("appel au modèle échoué (%s) : %s", purpose, e)
        return None

    # ------------------------------------------------------------ agent à outils
    def run_tools(self, messages: list[dict], tools: dict[str, tuple[dict, Callable[..., Any]]],
                  purpose: str, stop_tool: str, max_steps: int = 14, temperature: float = 0.0,
                  compact: str | None = None, keep: int = 1) -> Any:
        """Boucle ReAct : le modèle appelle des outils jusqu'à appeler `stop_tool`, dont on renvoie le résultat.

        `compact` : nom d'un outil volumineux (lecture de page) dont seuls les `keep` derniers résultats
        restent en entier dans le contexte ; les plus anciens sont remplacés par une mention courte.
        """
        if not self.ready():
            return None
        specs = [{"type": "function", "function": {"name": n, **spec}} for n, (spec, _) in tools.items()]
        msgs = list(messages)
        big: list[int] = []
        for step in range(max_steps):
            for i in big[:-keep] if keep else big:
                msgs[i]["content"] = "[page déjà lue : contenu retiré du contexte, les faits utiles sont déjà relevés]"
            t0 = time.time()
            try:
                extra = {"tool_choice": "auto"} if self.backend == "vllm" else {}   # Ollama : choix implicite
                r = self.client.chat.completions.create(
                    model=self.model, messages=msgs, tools=specs, temperature=temperature, top_p=0.8,
                    max_tokens=4096, **extra, **self.opts)
            except Exception as e:
                self._log(purpose, False, t0, note=f"{type(e).__name__}: {e}")
                log.warning("agent %s : appel échoué : %s", purpose, e)
                return None
            self._log(purpose, True, t0, r.usage, note=f"étape {step}")
            m = r.choices[0].message
            calls = m.tool_calls or []
            turn = {"role": "assistant", "content": m.content or ""}
            if calls:
                turn["tool_calls"] = [{"id": c.id, "type": "function",
                                       "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                      for c in calls]
            msgs.append(turn)
            if not calls:
                msgs.append({"role": "user", "content": f"Continue avec les outils, puis termine par {stop_tool}."})
                continue
            for c in calls:
                name = c.function.name
                try:
                    args = json.loads(c.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = None
                if name not in tools or args is None:
                    result = {"erreur": f"outil ou arguments invalides : {name}"}
                else:
                    try:
                        result = tools[name][1](**args)
                    except TypeError as e:
                        result = {"erreur": f"arguments invalides : {e}"}
                if name == stop_tool and args is not None:
                    return result
                if name == compact:
                    big.append(len(msgs))
                msgs.append({"role": "tool", "tool_call_id": c.id,
                             "content": result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)})
        log.warning("agent %s : nombre maximal d'étapes atteint", purpose)
        return None


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    return t.strip()
