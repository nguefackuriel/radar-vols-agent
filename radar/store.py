"""Base locale SQLite : mêmes collections que la base de l'agent d'origine
(deals, hotels, meta/status), plus un cache géographique et le journal des appels au modèle."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
  collection TEXT NOT NULL,
  id TEXT NOT NULL,
  data TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (collection, id)
);
CREATE TABLE IF NOT EXISTS geo (
  key TEXT PRIMARY KEY,           -- nom de ville normalisé
  name TEXT, iata TEXT, country TEXT, region TEXT, source TEXT, updated REAL
);
CREATE TABLE IF NOT EXISTS llm_calls (
  ts REAL, purpose TEXT, model TEXT, ok INTEGER, latency_ms INTEGER,
  prompt_tokens INTEGER, completion_tokens INTEGER, note TEXT
);
"""


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------ documents
    def all(self, collection: str) -> dict[str, dict]:
        cur = self.db.execute("SELECT id, data FROM docs WHERE collection=? ORDER BY id", (collection,))
        return {i: json.loads(d) for i, d in cur.fetchall()}

    def get(self, collection: str, doc_id: str) -> dict | None:
        r = self.db.execute("SELECT data FROM docs WHERE collection=? AND id=?", (collection, doc_id)).fetchone()
        return json.loads(r[0]) if r else None

    def put(self, collection: str, doc_id: str, data: dict) -> None:
        self.db.execute(
            "INSERT INTO docs(collection,id,data) VALUES(?,?,?) "
            "ON CONFLICT(collection,id) DO UPDATE SET data=excluded.data, version=version+1",
            (collection, doc_id, json.dumps(data, ensure_ascii=False, sort_keys=True)))

    def replace_all(self, collections: dict[str, dict[str, dict]]) -> None:
        with self.db:
            for col, docs in collections.items():
                self.db.execute("DELETE FROM docs WHERE collection=?", (col,))
                for i, d in docs.items():
                    self.put(col, i, d)

    def commit(self) -> None:
        self.db.commit()

    # ------------------------------------------------------------ géographie
    def geo_get(self, key: str) -> dict | None:
        r = self.db.execute("SELECT name, iata, country, region, source FROM geo WHERE key=?", (key,)).fetchone()
        return dict(zip(("name", "iata", "country", "region", "source"), r)) if r else None

    def geo_put(self, key: str, name: str, iata: str, country: str, region: str, source: str) -> None:
        self.db.execute(
            "INSERT INTO geo VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
            "name=excluded.name, iata=excluded.iata, country=excluded.country, region=excluded.region, "
            "source=excluded.source, updated=excluded.updated",
            (key, name, iata, country, region, source, time.time()))
        self.db.commit()

    # ------------------------------------------------------------ journal du modèle
    def log_llm(self, purpose: str, model: str, ok: bool, latency_ms: int,
                prompt_tokens: int = 0, completion_tokens: int = 0, note: str = "") -> None:
        self.db.execute("INSERT INTO llm_calls VALUES(?,?,?,?,?,?,?,?)",
                        (time.time(), purpose, model, int(ok), latency_ms, prompt_tokens, completion_tokens, note[:500]))
        self.db.commit()

    def llm_stats(self, since: float) -> dict:
        r = self.db.execute(
            "SELECT COUNT(*), SUM(ok), SUM(prompt_tokens), SUM(completion_tokens), SUM(latency_ms) "
            "FROM llm_calls WHERE ts>=?", (since,)).fetchone()
        return {"calls": r[0] or 0, "ok": r[1] or 0, "prompt_tokens": r[2] or 0,
                "completion_tokens": r[3] or 0, "seconds": round((r[4] or 0) / 1000)}
