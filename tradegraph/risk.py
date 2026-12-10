"""Screening and explainable risk assessment, computed on the Relate graph.

Signals (each comes with the Cypher evidence that produced it):
  1. destination      ship-to country is under comprehensive sanctions   -> hard stop
  2. name match       buyer name resolves to a sanctioned party           -> hard stop
                      (full-text index + vector index, then string similarity)
  3. network exposure shortest ownership/control path from the buyer to a
                      sanctioned party (1-3 hops)
  4. diversion        exports of this HS4 from the ship-to country to Russia/Belarus
                      jumped after 2022 (classic transshipment hub pattern)
  5. dual-use         the product is on the Common High Priority list
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from . import config, embed, store

NETWORK_RELS = "OWNS|DIRECTS|LINKED_TO|REPRESENTS|FAMILY_OF|ASSOCIATE_OF|MEMBER_OF|EMPLOYED_BY"
LEGAL_FORMS = {
    "llc", "ltd", "limited", "jsc", "ojsc", "cjsc", "pjsc", "ooo", "oao", "zao", "pao", "ao",
    "gmbh", "ag", "co", "company", "corp", "corporation", "inc", "plc", "llp", "fze", "fzco",
    "joint", "stock", "liability", "open", "closed", "public", "the", "of", "and",
    "obshchestvo", "ogranichennoy", "otvetstvennostyu", "aktsionernoe", "sa", "srl", "bv",
}
GENERIC_WORDS = {
    "components", "component", "trade", "trading", "group", "holding", "holdings",
    "international", "industries", "industry", "industrial", "engineering", "technologies",
    "technology", "tech", "systems", "solutions", "marine", "shipping", "scientific",
    "production", "enterprise", "research", "center", "centre", "plant", "factory",
    "electronics", "electronic", "services", "service", "management", "logistics", "import",
    "export", "global", "general", "development", "invest", "investment", "energy", "llp",
}
MATCH_THRESHOLD = 0.85
BASELINE_YEARS = (2019, 2020, 2021)
BASELINE_FLOOR = 100_000.0     # USD; avoids huge ratios on near-zero baselines
DIVERSION_RATIO = 5.0


# ---------------------------------------------------------------------------
# Name matching
# ---------------------------------------------------------------------------
def normalize(name: str) -> str:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode() or name
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    return " ".join(t for t in tokens if t not in LEGAL_FORMS)


def similarity(a: str, b: str) -> float:
    """Name similarity in [0, 1]: half order-insensitive edit similarity, half
    weighted token overlap in which generic business words count for little.
    "Steppe Components" vs "IQ Components" scores low; reordered names score 1."""
    ta, tb = set(normalize(a).split()), set(normalize(b).split())
    if not ta or not tb:
        return 0.0
    seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()

    def weight(token: str) -> float:
        return 0.2 if token in GENERIC_WORDS or len(token) <= 2 else 1.0

    inter = sum(weight(t) for t in ta & tb)
    union = sum(weight(t) for t in ta | tb)
    return round(0.5 * seq + 0.5 * (inter / union if union else 0.0), 3)


def _fulltext_query(name: str) -> str:
    tokens = [t for t in normalize(name).split() if len(t) > 1]
    return " ".join(f"{t}~" if len(t) > 4 else t for t in tokens[:8])


def _query_vector(db, text: str) -> list[float] | None:
    meta = store.rows(db, "MATCH (m:Meta {key: 'embedding'}) RETURN m.fake AS fake")
    if not meta:
        return None
    if meta[0]["fake"]:
        return embed.embed_texts([text], fake=True)[0]
    return embed.embed_query(text)


def screen(db, name: str, country: str | None = None, limit: int = 5,
           exclude_id: str | None = None) -> list[dict]:
    """Find candidate parties for `name` via full-text + vector search, rank by similarity."""
    cands: dict[str, dict] = {}
    ftq = _fulltext_query(name)
    if ftq:
        for r in store.rows(db, "CALL db.index.fulltext.queryNodes('entity_names', $q) "
                                "YIELD node, score RETURN node.id AS id, score LIMIT 25",
                            {"q": ftq}):
            cands.setdefault(r["id"], {"channels": set()})["channels"].add("full-text")
    vec = _query_vector(db, name)
    if vec is not None:
        for r in store.rows(db, f"MATCH (e:Entity) SEARCH e IN (VECTOR INDEX "
                                f"{embed.VECTOR_INDEX} FOR $v LIMIT 15) SCORE AS s "
                                f"RETURN e.id AS id, s", {"v": vec}):
            c = cands.setdefault(r["id"], {"channels": set()})
            c["channels"].add("vector")
            c["vector_score"] = round(r["s"], 3)
    cands.pop(exclude_id, None)
    if not cands:
        return []
    details = store.rows(db, """
        MATCH (e:Entity) WHERE e.id IN $ids AND NOT coalesce(e.synthetic, false)
        OPTIONAL MATCH (e)-[s:SANCTIONED_UNDER]->(p:Program)
        WITH e, collect(DISTINCT p.authority)[0..6] AS authorities, count(DISTINCT p) AS programs
        RETURN e.id AS id, e.name AS name, e.aliases AS aliases, e.schema AS schema,
               e.countries AS countries, e.sanctioned AS sanctioned, e.url AS url,
               authorities, programs""", {"ids": list(cands)})
    out = []
    for d in details:
        best = max([similarity(name, d["name"])] +
                   [similarity(name, a) for a in (d["aliases"] or [])])
        if country and d["countries"] and country.lower() in d["countries"]:
            best = min(1.0, best + 0.03)
        out.append({**d, "similarity": round(best, 3),
                    "channels": sorted(cands[d["id"]]["channels"]),
                    "vector_score": cands[d["id"]].get("vector_score")})
    out.sort(key=lambda r: (r["similarity"], r["vector_score"] or 0), reverse=True)
    return out[:limit]


# ---------------------------------------------------------------------------
# Graph signals
# ---------------------------------------------------------------------------
def network_paths(db, entity_id: str, max_hops: int = 3, limit: int = 5) -> list[dict]:
    """Shortest ownership/control paths from an entity to sanctioned parties."""
    q = f"""
    MATCH p = ANY SHORTEST (b:Entity {{id: $id}})-[:{NETWORK_RELS}]-{{1,{max_hops}}}
              (s:Entity WHERE s.sanctioned AND s.id <> $id)
    RETURN s.id AS target_id, s.name AS target, s.url AS url, length(p) AS hops,
           [n IN nodes(p) | n.name] AS names,
           [r IN relationships(p) | type(r)] AS rels,
           [r IN relationships(p) | startNode(r).name] AS rel_from,
           [r IN relationships(p) | coalesce(r.role, '')] AS roles,
           [r IN relationships(p) | coalesce(r.synthetic, false)] AS declared
    ORDER BY hops, target LIMIT {limit}"""
    return store.rows(db, q, {"id": entity_id})


def diversion_signal(db, transit: str, hs4: str) -> dict | None:
    """Pre-2022 baseline vs post-2022 peak of `transit` -> RU/BY exports of hs4."""
    transit = transit.upper()
    if transit not in config.TRANSIT_COUNTRIES:
        return None
    rows = store.rows(db, """
        MATCH (t:Country {iso2: $t})-[x:EXPORTS {hs4: $hs4}]->(s:Country)
        WHERE s.role = 'sanctioned' AND x.currency = 'USD'
        RETURN s.iso2 AS dest, x.year AS year, sum(x.value) AS value ORDER BY year""",
                      {"t": transit, "hs4": hs4})
    supply = store.rows(db, """
        MATCH (src:Country)-[x:EXPORTS {hs4: $hs4}]->(t:Country {iso2: $t})
        WHERE src.role = 'source'
        RETURN src.iso2 AS source, x.year AS year, x.value AS value, x.currency AS currency
        ORDER BY source, year""", {"t": transit, "hs4": hs4})
    if not rows:
        return None
    by_year: dict[int, float] = {}
    for r in rows:
        by_year[r["year"]] = by_year.get(r["year"], 0.0) + r["value"]
    base_vals = [by_year.get(y, 0.0) for y in BASELINE_YEARS]
    baseline = sum(base_vals) / len(base_vals)
    post = {y: v for y, v in by_year.items() if y >= 2022}
    if not post:
        return None
    peak_year = max(post, key=post.get)
    ratio = post[peak_year] / max(baseline, BASELINE_FLOOR)
    return {"transit": transit, "hs4": hs4, "baseline_2019_2021_usd": round(baseline),
            "peak_year": peak_year, "peak_usd": round(post[peak_year]),
            "ratio": round(ratio, 1), "series": by_year, "supply": supply,
            "flagged": ratio >= DIVERSION_RATIO}


# ---------------------------------------------------------------------------
# Inquiry assessment
# ---------------------------------------------------------------------------
def assess(db, inquiry_id: str) -> dict:
    found = store.rows(db, """
        MATCH (i:Inquiry {id: $id})-[:FROM_BUYER]->(b:Entity),
              (i)-[:FOR_PRODUCT]->(p:Product), (i)-[:SHIP_TO]->(c:Country)
        RETURN i {.*} AS inquiry, b {.id, .name, .countries, .synthetic} AS buyer,
               p {.*} AS product, c {.*} AS country""", {"id": inquiry_id})
    if not found:
        raise SystemExit(f"Inquiry {inquiry_id} not found")
    row = found[0]
    inq, buyer, product, country = row["inquiry"], row["buyer"], row["product"], row["country"]
    signals: list[dict] = []
    hard_stop = False

    if country["iso2"] in config.HIGH_RISK_DESTINATIONS:
        hard_stop = True
        signals.append({"signal": "destination", "points": 100, "hard_stop": True,
                        "detail": f"Ship-to country {country['name']} ({country['iso2']}) is "
                                  f"under comprehensive or sectoral sanctions."})

    matches = screen(db, buyer["name"], (buyer["countries"] or [None])[0], limit=3,
                     exclude_id=buyer["id"])
    top = matches[0] if matches else None
    if top and top["sanctioned"] and top["similarity"] >= MATCH_THRESHOLD:
        hard_stop = True
        signals.append({"signal": "name_match", "points": 100, "hard_stop": True,
                        "detail": f"Buyer name matches sanctioned party '{top['name']}' "
                                  f"(similarity {top['similarity']}, via "
                                  f"{'+'.join(top['channels'])}; {top['programs']} programs).",
                        "evidence": top["url"]})

    paths = network_paths(db, buyer["id"])
    if paths:
        hops = paths[0]["hops"]
        pts = {1: 45, 2: 35, 3: 20}.get(hops, 10)
        chain = describe_path(paths[0])
        signals.append({"signal": "network", "points": pts, "hard_stop": False,
                        "detail": f"{hops}-hop control path to sanctioned party: {chain}",
                        "evidence": paths[0]["url"], "paths": paths})

    div = diversion_signal(db, country["iso2"], product["hs4"])
    if div and div["flagged"]:
        signals.append({
            "signal": "diversion", "points": 25 if div["ratio"] < 50 else 35, "hard_stop": False,
            "detail": (f"{country['name']} exports of HS {product['hs4']} to Russia/Belarus rose "
                       f"from ${div['baseline_2019_2021_usd']:,}/yr (2019-21 avg) to "
                       f"${div['peak_usd']:,} in {div['peak_year']} ({div['ratio']}x, "
                       f"UN Comtrade)."), "data": div})

    if product.get("dual_use"):
        signals.append({"signal": "dual_use", "points": 10, "hard_stop": False,
                        "detail": f"HS {product['hs4']} ({product['description']}) is on the "
                                  f"Common High Priority dual-use list."})

    score = min(100, sum(s["points"] for s in signals))
    if hard_stop or score >= 60:
        verdict = "DECLINE"
    elif score >= 30:
        verdict = "MANUAL_REVIEW"
    else:
        verdict = "PROCEED"
    return {"inquiry": inq, "buyer": buyer, "product": product, "ship_to": country,
            "score": score, "verdict": verdict, "signals": signals,
            "name_candidates": matches}


def describe_path(path: dict) -> str:
    """Render a path as 'A <-OWNS- B -DIRECTS-> C' using relationship direction."""
    names = path["names"]
    out = names[0]
    for i, rel in enumerate(path["rels"]):
        nxt = names[i + 1]
        tag = rel + (" (declared)" if path["declared"][i] else "")
        out += f" -{tag}-> {nxt}" if path["rel_from"][i] == names[i] else f" <-{tag}- {nxt}"
    return out


def subgraph_query(inquiry_id: str) -> tuple[str, dict]:
    """Cypher returning the nodes and relationships that explain an assessment."""
    q = f"""
    MATCH (i:Inquiry {{id: $id}})-[r1:FROM_BUYER]->(b:Entity)
    MATCH (i)-[r2:FOR_PRODUCT]->(p:Product)
    MATCH (i)-[r3:SHIP_TO]->(c:Country)
    OPTIONAL MATCH path = ANY SHORTEST (b)-[:{NETWORK_RELS}]-{{1,3}}
                   (s:Entity WHERE s.sanctioned AND s.id <> b.id)
    OPTIONAL MATCH (c)-[x:EXPORTS]->(dst:Country {{role: 'sanctioned'}})
      WHERE x.hs4 = p.hs4 AND x.year >= 2021 AND x.currency = 'USD'
    OPTIONAL MATCH (s)-[su:SANCTIONED_UNDER]->(prog:Program)
    RETURN i, r1, b, r2, p, r3, c, path, x, dst, su, prog LIMIT 40"""
    return q, {"id": inquiry_id}


def render_html(db, inquiry_id: str, out_path: str) -> str:
    """Interactive HTML graph of the evidence (needs the optional neo4j-viz package)."""
    from relate.viz import render_html as viz_render, to_visualization_graph
    q, params = subgraph_query(inquiry_id)
    vg = to_visualization_graph(db.execute(q, params), node_caption={
        "Inquiry": "id", "Entity": "name", "Country": "name", "Product": "hs4",
        "Program": "authority"})
    # Highlight what matters: sanctioned parties red, synthetic (demo) parties amber.
    for node in vg.nodes:
        props = node.properties or {}
        labels = props.get("labels") or []
        if "Entity" in labels:
            if props.get("sanctioned"):
                node.color, node.size = "#d62728", 28
            elif props.get("synthetic"):
                node.color, node.size = "#ffb000", 30
            else:
                node.color = "#8c6bb1"
        elif "Program" in labels:
            node.color, node.size = "#f4a6a6", 14
    html = viz_render(vg)
    html = str(html.data) if hasattr(html, "data") else str(html)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out_path
