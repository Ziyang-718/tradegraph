"""Build the TradeGraph Relate store from the normalized source extracts.

Graph model
-----------
(:Entity)   a sanctioned party or a party linked to one (company, person, vessel ...)
(:Country)  ISO2 country, with a `role`: source / transit / sanctioned / other
(:Program)  a sanctions program (e.g. EU 833/2014, OFAC RUSSIA-EO14024)
(:Product)  an HS4 dual-use heading
(:Inquiry)  a (synthetic) customer inquiry: buyer + product + destination

(:Entity)-[:LOCATED_IN]->(:Country)
(:Entity)-[:SANCTIONED_UNDER {start_date}]->(:Program)-[:ISSUED_BY]->(:Country)
(:Entity)-[:OWNS|DIRECTS|FAMILY_OF|LINKED_TO|REPRESENTS|...]->(:Entity)
(:Country)-[:EXPORTS {hs4, year, value, currency, source}]->(:Country)
(:Inquiry)-[:FROM_BUYER]->(:Entity), -[:FOR_PRODUCT]->(:Product), -[:SHIP_TO]->(:Country)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import time
from pathlib import Path

from . import config, store

SANCTIONS_PATH = config.SOURCES_DIR / "opensanctions_subset.jsonl.gz"
TRADE_PATH = config.SOURCES_DIR / "trade_flows.jsonl"

INDEXES = [
    "CREATE INDEX entity_id IF NOT EXISTS FOR (e:Entity) ON (e.id)",
    "CREATE INDEX country_iso IF NOT EXISTS FOR (c:Country) ON (c.iso2)",
    "CREATE INDEX program_key IF NOT EXISTS FOR (p:Program) ON (p.key)",
    "CREATE INDEX product_hs4 IF NOT EXISTS FOR (p:Product) ON (p.hs4)",
    "CREATE INDEX inquiry_id IF NOT EXISTS FOR (i:Inquiry) ON (i.id)",
]
FULLTEXT = ("CREATE FULLTEXT INDEX entity_names IF NOT EXISTS "
            "FOR (e:Entity) ON EACH [e.name, e.search_text]")


def country_role(iso2: str) -> str:
    iso2 = iso2.upper()
    if iso2 in config.SANCTIONED_COUNTRIES or iso2 in {"IR", "KP"}:
        return "sanctioned"
    if iso2 in config.TRANSIT_COUNTRIES:
        return "transit"
    if iso2 in config.SOURCE_COUNTRIES or iso2 == "EU":
        return "source"
    return "other"


def program_key(rec: dict) -> str:
    if rec["program_id"]:
        return rec["program_id"]
    raw = f"{rec['authority']}|{rec['program']}|{rec['country']}"
    return "P-" + hashlib.sha1(raw.encode()).hexdigest()[:12]


def load_sanctions(path: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"entity": [], "link": [], "sanction": [], "meta": []}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            out[rec["kind"]].append(rec)
    return out


def entity_row(e: dict, synthetic: bool = False) -> dict:
    text = " | ".join([e["name"], *e.get("aliases", [])])
    return {
        "id": e["id"], "name": e["name"], "schema": e.get("schema", "Company"),
        "aliases": e.get("aliases", []), "countries": e.get("countries", []),
        "sanctioned": bool(e.get("target")), "topics": e.get("topics", []),
        "datasets": e.get("datasets", []), "birth_date": e.get("birth_date", ""),
        "incorporation_date": e.get("incorporation_date", ""), "sector": e.get("sector", ""),
        "address": e.get("address", ""), "notes": e.get("notes", ""),
        "identifiers": json.dumps(e.get("identifiers", {}), ensure_ascii=False),
        "url": e.get("url", ""), "search_text": text[:2000], "synthetic": synthetic,
    }


def build(store_path: Path, inquiries_path: Path | None = None) -> None:
    t0 = time.time()
    if store_path.exists():
        if store_path.is_dir():
            shutil.rmtree(store_path)
        else:
            store_path.unlink()
    for suffix in ("-wal", ".wal", "-shm", ".lock"):
        side = Path(str(store_path) + suffix)
        if side.exists():
            side.unlink()

    data = load_sanctions(SANCTIONS_PATH)
    flows = [json.loads(l) for l in open(TRADE_PATH, encoding="utf-8")]
    db = store.connect(store_path)
    print(f"[build] {store_path}")
    for q in INDEXES:
        db.execute(q)

    # Countries: every country referenced anywhere, plus the configured roles.
    isos = {c.upper() for e in data["entity"] for c in e["countries"] if len(c) == 2}
    isos |= {s["country"].upper() for s in data["sanction"] if len(s["country"]) == 2}
    isos |= {f["reporter"] for f in flows} | {f["partner"] for f in flows}
    isos |= set(config.COUNTRY_NAMES)
    countries = [{"iso2": c, "name": config.COUNTRY_NAMES.get(c, c), "role": country_role(c)}
                 for c in sorted(isos)]
    countries.append({"iso2": "EU", "name": "European Union (EU-27)", "role": "source"}) \
        if "EU" not in isos else None
    store.batched(db, "UNWIND $rows AS r MERGE (c:Country {iso2: r.iso2}) "
                      "SET c.name = r.name, c.role = r.role", countries, label="countries")

    products = [{"hs4": k, "description": v} for k, v in config.PRODUCTS.items()]
    store.batched(db, "UNWIND $rows AS r MERGE (p:Product {hs4: r.hs4}) "
                      "SET p.description = r.description, p.dual_use = true",
                  products, label="products")

    entities = [entity_row(e) for e in data["entity"]]
    store.batched(db, "UNWIND $rows AS r CREATE (e:Entity) SET e = r", entities,
                  label="entities")
    located = [{"id": e["id"], "iso2": c.upper()} for e in data["entity"]
               for c in e["countries"] if len(c) == 2]
    store.batched(db, "UNWIND $rows AS r MATCH (e:Entity {id: r.id}) "
                      "MATCH (c:Country {iso2: r.iso2}) MERGE (e)-[:LOCATED_IN]->(c)",
                  located, label="LOCATED_IN")

    programs: dict[str, dict] = {}
    designations = []
    for s in data["sanction"]:
        key = program_key(s)
        programs.setdefault(key, {
            "key": key, "program_id": s["program_id"],
            "name": s["program"] or s["program_id"] or s["authority"],
            "authority": s["authority"], "issuer": s["country"].upper(),
        })
        designations.append({"id": s["entity"], "key": key, "start_date": s["start_date"]})
    store.batched(db, "UNWIND $rows AS r CREATE (p:Program) SET p = r",
                  list(programs.values()), label="programs")
    store.batched(db, "UNWIND $rows AS r MATCH (p:Program {key: r.key}) "
                      "MATCH (c:Country {iso2: r.issuer}) MERGE (p)-[:ISSUED_BY]->(c)",
                  [p for p in programs.values() if len(p["issuer"]) == 2], label="ISSUED_BY")
    store.batched(db, "UNWIND $rows AS r MATCH (e:Entity {id: r.id}) "
                      "MATCH (p:Program {key: r.key}) "
                      "MERGE (e)-[s:SANCTIONED_UNDER]->(p) SET s.start_date = r.start_date",
                  designations, label="SANCTIONED_UNDER")
    # A party is "sanctioned" if it is a target or carries at least one designation.
    db.execute("MATCH (e:Entity) WHERE EXISTS { (e)-[:SANCTIONED_UNDER]->() } "
               "SET e.sanctioned = true")

    for rel in config.LINK_TYPES:
        links = [{"source": lk["source"], "target": lk["target"], "role": lk["role"],
                  "percentage": lk["percentage"], "start_date": lk["start_date"],
                  "ftm_id": lk["id"], "datasets": lk["datasets"]}
                 for lk in data["link"] if lk["type"] == rel]
        if not links:
            continue
        store.batched(db, f"UNWIND $rows AS r MATCH (a:Entity {{id: r.source}}) "
                          f"MATCH (b:Entity {{id: r.target}}) CREATE (a)-[l:{rel}]->(b) "
                          f"SET l.role = r.role, l.percentage = r.percentage, "
                          f"l.start_date = r.start_date, l.ftm_id = r.ftm_id, "
                          f"l.datasets = r.datasets", links, label=rel)

    store.batched(db, "UNWIND $rows AS r MATCH (a:Country {iso2: r.reporter}) "
                      "MATCH (b:Country {iso2: r.partner}) CREATE (a)-[x:EXPORTS]->(b) "
                      "SET x.hs4 = r.hs4, x.year = r.year, x.value = r.value, "
                      "x.currency = r.currency, x.source = r.source, x.net_kg = r.net_kg",
                  flows, label="EXPORTS")

    if inquiries_path and inquiries_path.exists():
        load_inquiries(db, inquiries_path)

    db.execute(FULLTEXT)
    db.close()
    size = store_path.stat().st_size / 1e6 if store_path.is_file() else 0
    print(f"[build] done in {time.time() - t0:.1f}s, store size {size:.1f} MB")


def load_inquiries(db, path: Path) -> None:
    """Load synthetic inquiries. Buyers are fictional companies (synthetic=true)
    whose declared relationships point at real parties in the graph."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    buyers, links, inquiries = [], [], []
    for inq in doc["inquiries"]:
        b = inq["buyer"]
        buyers.append(entity_row({**b, "target": False, "url": "", "datasets": ["synthetic"]},
                                 synthetic=True))
        for lk in b.get("declared_links", []):
            links.append({"source": b["id"] if lk.get("direction", "in") == "out" else lk["entity"],
                          "target": lk["entity"] if lk.get("direction", "in") == "out" else b["id"],
                          "type": lk["type"], "role": lk.get("role", ""),
                          "evidence": lk.get("evidence", "")})
        inquiries.append({
            "id": inq["id"], "received_at": inq["received_at"], "subject": inq["subject"],
            "message": inq["message"], "buyer_id": b["id"], "hs4": inq["hs4"],
            "ship_to": inq["ship_to"].upper(), "quantity": inq.get("quantity", ""),
            "value_usd": inq.get("value_usd"), "synthetic": True,
        })
    store.batched(db, "UNWIND $rows AS r CREATE (e:Entity) SET e = r", buyers,
                  label="synthetic buyers")
    store.batched(db, "UNWIND $rows AS r MATCH (e:Entity {id: r.id}) "
                      "UNWIND r.countries AS iso MATCH (c:Country {iso2: toUpper(iso)}) "
                      "MERGE (e)-[:LOCATED_IN]->(c)", buyers)
    for rel in sorted({lk["type"] for lk in links}):
        store.batched(db, f"UNWIND $rows AS r MATCH (a:Entity {{id: r.source}}) "
                          f"MATCH (b:Entity {{id: r.target}}) CREATE (a)-[l:{rel}]->(b) "
                          f"SET l.role = r.role, l.evidence = r.evidence, l.synthetic = true",
                      [lk for lk in links if lk["type"] == rel])
    store.batched(db, "UNWIND $rows AS r CREATE (i:Inquiry) SET i = r WITH i, r "
                      "MATCH (b:Entity {id: r.buyer_id}) MATCH (p:Product {hs4: r.hs4}) "
                      "MATCH (c:Country {iso2: r.ship_to}) "
                      "CREATE (i)-[:FROM_BUYER]->(b), (i)-[:FOR_PRODUCT]->(p), "
                      "(i)-[:SHIP_TO]->(c)", inquiries, label="inquiries")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Build the TradeGraph Relate store")
    ap.add_argument("--store", type=Path, default=config.STORE_PATH)
    ap.add_argument("--inquiries", type=Path, default=config.INQUIRIES_PATH)
    args = ap.parse_args(argv)
    build(args.store, args.inquiries)


if __name__ == "__main__":
    main()
