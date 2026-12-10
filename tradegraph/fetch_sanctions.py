"""Download the OpenSanctions `sanctions` collection (FollowTheMoney format) and extract
the sub-graph around sanctioned parties from the focus countries.

Why FtM and not targets.simple.csv: the simple CSV has one row per party and no
relationships. The FtM stream also carries Ownership, Directorship, Family,
UnknownLink, Representation ... records, which become graph edges.

Output: data/sources/opensanctions_subset.jsonl.gz (gzip JSON lines) with three record kinds:
  {"kind": "entity", ...}    one party (company, person, vessel ...)
  {"kind": "link", ...}      a relationship between two parties
  {"kind": "sanction", ...}  a sanction designation (program, authority, date)

Data license: OpenSanctions, CC BY-NC 4.0 (non-commercial use only).
"""
from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter
from pathlib import Path

from . import config
from .http import download, get_json

INDEX_URL = "https://data.opensanctions.org/datasets/latest/{dataset}/index.json"
OUT_PATH = config.SOURCES_DIR / "opensanctions_subset.jsonl.gz"
ENTITY_URL = "https://www.opensanctions.org/entities/{id}/"

COUNTRY_PROPS = ("country", "jurisdiction", "nationality", "citizenship", "flag",
                 "mainCountry", "registrationCountry")
ID_PROPS = ("innCode", "ogrnCode", "registrationNumber", "imoNumber", "taxNumber",
            "leiCode", "swiftBic", "mmsi", "callSign")


def resolve_ftm_url(dataset: str) -> tuple[str, dict]:
    index = get_json(INDEX_URL.format(dataset=dataset))
    for res in index.get("resources", []):
        if res.get("name") == "entities.ftm.json":
            meta = {k: index.get(k) for k in ("name", "title", "updated_at", "version",
                                              "entity_count", "target_count")}
            return res["url"], meta
    raise RuntimeError("entities.ftm.json not found in the dataset index")


def countries_of(props: dict) -> list[str]:
    out: list[str] = []
    for key in COUNTRY_PROPS:
        for value in props.get(key, []):
            value = value.lower()
            if value not in out:
                out.append(value)
    return out


def first(props: dict, key: str, limit: int | None = None) -> str:
    values = props.get(key) or [""]
    value = values[0]
    return value[:limit] if limit else value


def compact_entity(ent: dict) -> dict:
    props = ent.get("properties", {})
    names = props.get("name", []) + props.get("alias", []) + props.get("previousName", [])
    caption = ent.get("caption") or (names[0] if names else ent["id"])
    aliases = []
    for name in names:
        if name != caption and name not in aliases:
            aliases.append(name)
    identifiers = {k: props[k][0] for k in ID_PROPS if props.get(k)}
    return {
        "kind": "entity",
        "id": ent["id"],
        "schema": ent["schema"],
        "name": caption,
        "aliases": aliases[:10],
        "countries": countries_of(props),
        "target": bool(ent.get("target")),
        "topics": props.get("topics", []),
        "datasets": ent.get("datasets", []),
        "birth_date": first(props, "birthDate"),
        "incorporation_date": first(props, "incorporationDate"),
        "sector": first(props, "sector", 120),
        "address": first(props, "address", 200),
        "notes": first(props, "notes", 500),
        "identifiers": identifiers,
        "first_seen": ent.get("first_seen", ""),
        "last_change": ent.get("last_change", ""),
        "url": ENTITY_URL.format(id=ent["id"]),
    }


def extract(ftm_path: Path, focus: set[str]) -> dict[str, list[dict]]:
    """Two passes over the FtM stream: (1) parties + links, (2) sanctions of kept parties."""
    parties: dict[str, dict] = {}
    links: list[dict] = []
    with open(ftm_path, encoding="utf-8") as fh:
        for line in fh:
            ent = json.loads(line)
            schema = ent["schema"]
            if schema in config.PARTY_SCHEMAS:
                parties[ent["id"]] = ent
            elif schema in config.LINK_SCHEMAS:
                src_prop, dst_prop, rel = config.LINK_SCHEMAS[schema]
                props = ent.get("properties", {})
                role = first(props, "role") or first(props, "relationship") or ent.get("caption", "")
                for src in props.get(src_prop, []):
                    for dst in props.get(dst_prop, []):
                        links.append({
                            "kind": "link", "id": ent["id"], "type": rel, "schema": schema,
                            "source": src, "target": dst, "role": role[:120],
                            "percentage": first(props, "percentage"),
                            "start_date": first(props, "startDate"),
                            "datasets": ent.get("datasets", []),
                        })

    seeds = {pid for pid, ent in parties.items()
             if set(countries_of(ent.get("properties", {}))) & focus}
    kept_links = [lk for lk in links
                  if (lk["source"] in seeds or lk["target"] in seeds)
                  and lk["source"] in parties and lk["target"] in parties]
    keep = set(seeds)
    for lk in kept_links:
        keep.update((lk["source"], lk["target"]))

    sanctions: list[dict] = []
    seen: set[tuple] = set()
    with open(ftm_path, encoding="utf-8") as fh:
        for line in fh:
            if '"Sanction"' not in line:
                continue
            ent = json.loads(line)
            if ent["schema"] != "Sanction":
                continue
            props = ent.get("properties", {})
            for target in props.get("entity", []):
                if target not in keep:
                    continue
                program_id = first(props, "programId")
                authority = first(props, "authority", 200)
                program = first(props, "program", 300)
                key = (target, program_id or program, authority)
                if key in seen:
                    continue
                seen.add(key)
                sanctions.append({
                    "kind": "sanction", "entity": target,
                    "program_id": program_id, "program": program, "authority": authority,
                    "country": first(props, "country").lower(),
                    "start_date": first(props, "startDate") or first(props, "listingDate"),
                    "datasets": ent.get("datasets", [])[:3],
                })

    entities = [compact_entity(parties[pid]) for pid in sorted(keep)]
    return {"entity": entities, "link": kept_links, "sanction": sanctions}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", default="sanctions")
    ap.add_argument("--countries", default=",".join(config.FOCUS_COUNTRIES),
                    help="ISO2 focus countries, comma separated")
    ap.add_argument("--cache-hours", type=float, default=24)
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    args = ap.parse_args(argv)

    url, meta = resolve_ftm_url(args.dataset)
    ftm_path = download(url, config.RAW_DIR / f"{args.dataset}.entities.ftm.json",
                        max_age_hours=args.cache_hours)
    focus = {c.strip().lower() for c in args.countries.split(",") if c.strip()}
    result = extract(ftm_path, focus)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(args.out, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": "meta", "source": "OpenSanctions", "license": "CC BY-NC 4.0",
                             "focus_countries": sorted(focus), **meta}, ensure_ascii=False) + "\n")
        for kind in ("entity", "link", "sanction"):
            for rec in result[kind]:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    schemas = Counter(e["schema"] for e in result["entity"])
    link_types = Counter(lk["type"] for lk in result["link"])
    print(f"[saved] {args.out}")
    print(f"  entities: {len(result['entity'])} {dict(schemas)}")
    print(f"  links:    {len(result['link'])} {dict(link_types)}")
    print(f"  sanctions:{len(result['sanction'])}")


if __name__ == "__main__":
    main()
