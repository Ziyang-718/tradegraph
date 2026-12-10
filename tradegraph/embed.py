"""Embeddings: OpenAI-compatible /embeddings client + writing vectors into Relate.

Default model: Qwen/Qwen3-Embedding-0.6B on SiliconFlow with 256 dimensions
(multilingual, so a Chinese or Russian query can match a Latin-script name).
The vectors live on the :Entity nodes in the Relate store and are searched
with a Relate VECTOR INDEX, so no separate vector database is needed.

Vectors are cached in data/cache/ keyed by (model, dim, text) so a rebuild
never pays for the same text twice.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
from pathlib import Path

from . import config, store
from .http import post_json

VECTOR_INDEX = "entity_embedding"
BATCH = 32  # SiliconFlow accepts at most 32 inputs per request


class EmbeddingUnavailable(RuntimeError):
    pass


def _cache_path() -> Path:
    safe = config.EMBED_MODEL.replace("/", "_")
    return config.CACHE_DIR / f"embeddings_{safe}_{config.EMBED_DIM}.jsonl"


def _key(text: str) -> str:
    return hashlib.sha1(f"{config.EMBED_MODEL}|{config.EMBED_DIM}|{text}".encode()).hexdigest()


def _load_cache() -> dict[str, list[float]]:
    path = _cache_path()
    cache: dict[str, list[float]] = {}
    if path.exists():
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                rec = json.loads(line)
                cache[rec["k"]] = rec["v"]
    return cache


def _remote(texts: list[str]) -> list[list[float]]:
    if not config.EMBED_API_KEY:
        raise EmbeddingUnavailable(
            "No embedding API key. Set SILICONFLOW_API_KEY (or EMBED_API_KEY) in .env")
    payload = {"model": config.EMBED_MODEL, "input": texts, "encoding_format": "float"}
    if config.EMBED_DIM and config.EMBED_MODEL.startswith("Qwen/Qwen3"):
        payload["dimensions"] = config.EMBED_DIM
    data = post_json(f"{config.EMBED_BASE_URL.rstrip('/')}/embeddings", payload,
                     headers={"Authorization": f"Bearer {config.EMBED_API_KEY}"})
    items = sorted(data["data"], key=lambda d: d["index"])
    return [_normalize(d["embedding"]) for d in items]


def _fake(text: str) -> list[float]:
    """Deterministic hashed character-trigram vector. ONLY for offline tests:
    it is lexical, not semantic."""
    vec = [0.0] * config.EMBED_DIM
    padded = f"  {text.lower()}  "
    for i in range(len(padded) - 2):
        h = int(hashlib.md5(padded[i:i + 3].encode()).hexdigest(), 16)
        vec[h % config.EMBED_DIM] += 1.0 if (h >> 8) & 1 else -1.0
    return _normalize(vec)


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_texts(texts: list[str], fake: bool = False, progress: bool = False) -> list[list[float]]:
    if fake:
        return [_fake(t) for t in texts]
    cache = _load_cache()
    missing = [t for t in dict.fromkeys(texts) if _key(t) not in cache]
    if missing:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            for start in range(0, len(missing), BATCH):
                chunk = missing[start:start + BATCH]
                for text, vec in zip(chunk, _remote(chunk)):
                    cache[_key(text)] = vec
                    fh.write(json.dumps({"k": _key(text), "v": [round(x, 6) for x in vec]}) + "\n")
                if progress:
                    print(f"\r  embedded {min(start + BATCH, len(missing))}/{len(missing)}",
                          end="", flush=True)
        if progress:
            print()
    return [cache[_key(t)] for t in texts]


def embed_query(text: str) -> list[float] | None:
    """Embed a query; returns None (instead of failing) when no key is configured."""
    try:
        return embed_texts([text])[0]
    except EmbeddingUnavailable:
        return None


def entity_text(row: dict) -> str:
    parts = [row["name"], *(row.get("aliases") or [])[:5]]
    if row.get("countries"):
        parts.append("country: " + ", ".join(row["countries"]))
    if row.get("sector"):
        parts.append(row["sector"])
    return " | ".join(p for p in parts if p)[:1500]


def embed_store(store_path: Path, fake: bool = False) -> None:
    db = store.connect(store_path)
    todo = store.rows(db, "MATCH (e:Entity) WHERE e.schema IN $schemas OR e.synthetic "
                          "RETURN e.id AS id, e.name AS name, e.aliases AS aliases, "
                          "e.countries AS countries, e.sector AS sector",
                      {"schemas": sorted(config.EMBED_SCHEMAS)})
    print(f"[embed] {len(todo)} entities with {'FAKE offline' if fake else config.EMBED_MODEL} "
          f"({config.EMBED_DIM} dims)")
    t0 = time.time()
    vectors = embed_texts([entity_text(r) for r in todo], fake=fake, progress=True)
    rows = [{"id": r["id"], "v": v} for r, v in zip(todo, vectors)]
    store.batched(db, f"UNWIND $rows AS r MATCH (e:Entity {{id: r.id}}) "
                      f"SET e.embedding = vector(r.v, {config.EMBED_DIM}, FLOAT32)",
                  rows, size=1000, label="vectors written")
    db.execute(f"DROP INDEX {VECTOR_INDEX} IF EXISTS")
    db.execute(
        f"CREATE VECTOR INDEX {VECTOR_INDEX} IF NOT EXISTS FOR (e:Entity) ON (e.embedding) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {config.EMBED_DIM}, "
        f"`vector.similarity_function`: 'cosine'}}}}")
    # Record which model produced the vectors, so queries use the same one.
    db.execute("MERGE (m:Meta {key: 'embedding'}) SET m.model = $model, m.dim = $dim, "
               "m.fake = $fake", {"model": config.EMBED_MODEL, "dim": config.EMBED_DIM,
                                  "fake": fake})
    db.close()
    print(f"[embed] done in {time.time() - t0:.1f}s")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Embed entities into the Relate store")
    ap.add_argument("--store", type=Path, default=config.STORE_PATH)
    ap.add_argument("--fake", action="store_true",
                    help="offline lexical vectors for tests (no API key, not semantic)")
    args = ap.parse_args(argv)
    embed_store(args.store, fake=args.fake)


if __name__ == "__main__":
    main()
