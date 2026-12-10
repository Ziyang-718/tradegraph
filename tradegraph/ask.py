"""GraphRAG: answer a compliance question from the Relate graph, with citations.

Retrieval is graph-native:
  1. seed  - vector search (Relate VECTOR INDEX) + full-text search over entity names,
             plus any inquiry id, country or HS4 code mentioned in the question
  2. expand- walk the graph around each seed: control links, sanction programs,
             countries, and the trade flows of the mentioned product/country
  3. cite  - every fact becomes a numbered line with its source URL
  4. write - an LLM writes the answer using only those numbered facts

Without an LLM key the retrieved facts are printed instead of an answer.
"""
from __future__ import annotations

import re

from . import config, risk, store
from .http import post_json

STOPWORDS = set("""a an and are as at be by can do does for from has have how i in is it
its me of on or our should that the their them they this to was we what when where which
who why will with you your any all about into via there trade ship sell buy export exports
company companies sanctioned sanction sanctions risk linked owned owner own""".split())

MAX_FACTS = 30

SYSTEM_PROMPT = """You are an export-compliance analyst. Answer ONLY from the numbered facts
provided. Cite facts inline like [3]. If the facts do not answer the question, say so.
Never invent parties, numbers or relationships. Keep it under 200 words. Facts marked
(synthetic) describe fictional demo inquiries and buyers."""


def _seed_entities(db, question: str, k: int) -> list[dict]:
    seeds: dict[str, dict] = {}
    words = [w for w in re.findall(r"[\w\-\.]+", question) if w.lower() not in STOPWORDS
             and len(w) > 2 and not re.fullmatch(r"\d+", w)]
    if words:
        q = " ".join(f"{w}~" if len(w) > 4 else w for w in words[:10])
        for r in store.rows(db, "CALL db.index.fulltext.queryNodes('entity_names', $q) "
                                "YIELD node, score RETURN node.id AS id, node.name AS name, "
                                "score LIMIT $k", {"q": q, "k": k}):
            seeds.setdefault(r["id"], {**r, "via": "full-text"})
    vec = risk._query_vector(db, question)
    if vec is not None:
        for r in store.rows(db, "MATCH (e:Entity) SEARCH e IN (VECTOR INDEX entity_embedding "
                                "FOR $v LIMIT $k) SCORE AS s RETURN e.id AS id, e.name AS name, s",
                            {"v": vec, "k": k}):
            seeds.setdefault(r["id"], {**r, "via": "vector"})
    return list(seeds.values())[:k]


def retrieve(db, question: str, k: int = 8) -> list[str]:
    facts: list[str] = []

    def add(text: str, source: str = "") -> None:
        line = f"{text} (source: {source})" if source else text
        if line not in facts:
            facts.append(line)

    inquiry_ids = sorted(set(re.findall(r"INQ-\d{3}", question.upper())))
    for iid in inquiry_ids:
        a = risk.assess(db, iid)
        add(f"Inquiry {iid} (synthetic): buyer {a['buyer']['name']}, HS {a['product']['hs4']}, "
            f"ship to {a['ship_to']['name']}; verdict {a['verdict']} with score {a['score']}/100.")
        for s in a["signals"]:
            add(f"Inquiry {iid} signal '{s['signal']}': {s['detail']}", s.get("evidence", ""))

    upper = question.upper()
    countries = [c for c, n in config.COUNTRY_NAMES.items()
                 if re.search(rf"\b{c}\b", upper) or n.upper() in upper]
    hs_codes = [h for h in config.PRODUCTS if h in question]
    for c in countries:
        for h in hs_codes or list(config.PRODUCTS)[:3]:
            d = risk.diversion_signal(db, c, h)
            if d:
                add(f"{config.COUNTRY_NAMES[c]} exports of HS {h} ({config.PRODUCTS[h]}) to "
                    f"Russia/Belarus: 2019-21 average ${d['baseline_2019_2021_usd']:,}/yr, "
                    f"peak ${d['peak_usd']:,} in {d['peak_year']} ({d['ratio']}x).",
                    "UN Comtrade")

    # When the question is about a specific inquiry, keep only a few extra seeds.
    for seed in _seed_entities(db, question, 3 if inquiry_ids else k):
        info = store.rows(db, """
            MATCH (e:Entity {id: $id})
            OPTIONAL MATCH (e)-[:SANCTIONED_UNDER]->(p:Program)
            WITH e, collect(DISTINCT p.authority)[0..5] AS auth, count(DISTINCT p) AS n
            RETURN e.name AS name, e.schema AS schema, e.countries AS countries,
                   e.sanctioned AS sanctioned, e.synthetic AS synthetic, e.url AS url,
                   auth, n, e.notes AS notes""", {"id": seed["id"]})[0]
        tag = " (synthetic)" if info["synthetic"] else ""
        status = (f"sanctioned under {info['n']} programs by {', '.join(info['auth'])}"
                  if info["sanctioned"] and info["n"] else
                  "sanctioned" if info["sanctioned"] else "not itself sanctioned")
        add(f"{info['name']}{tag} is a {info['schema']} in {', '.join(info['countries']) or 'n/a'}; "
            f"{status}." + (f" Notes: {' '.join(info['notes'].split())[:160]}"
                             if info["notes"] else ""),
            info["url"])
        for p in risk.network_paths(db, seed["id"], max_hops=2, limit=3):
            add(f"Control path: {risk.describe_path(p)}", p["url"])
    return facts[:MAX_FACTS]


def llm(question: str, facts: list[str]) -> str | None:
    if not config.LLM_API_KEY:
        return None
    numbered = "\n".join(f"[{i + 1}] {f}" for i, f in enumerate(facts))
    payload = {"model": config.LLM_MODEL, "temperature": 0.1, "messages": [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Facts:\n{numbered}\n\nQuestion: {question}"}]}
    data = post_json(f"{config.LLM_BASE_URL.rstrip('/')}/chat/completions", payload,
                     headers={"Authorization": f"Bearer {config.LLM_API_KEY}"}, timeout=120)
    return data["choices"][0]["message"]["content"].strip()


def main(question: str, store_path=None, k: int = 8, show_context: bool = False) -> None:
    with store.session(store_path) as db:
        facts = retrieve(db, question, k=k)
    if not facts:
        print("No relevant facts found in the graph.")
        return
    answer = llm(question, facts)
    if answer is None:
        print("(no LLM key configured: showing the retrieved graph facts instead)\n")
        show_context = True
    else:
        print(answer)
    if show_context:
        print("\nGraph facts:")
        for i, f in enumerate(facts):
            print(f"  [{i + 1}] {f}")
