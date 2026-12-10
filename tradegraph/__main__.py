"""TradeGraph command line.

  python -m tradegraph fetch            download OpenSanctions + trade flows (no keys needed)
  python -m tradegraph build            build the Relate store data/tradegraph/
  python -m tradegraph embed            add entity embeddings + vector index (needs API key)
  python -m tradegraph stats            node / relationship counts
  python -m tradegraph inquiries        assess every inquiry, one line each
  python -m tradegraph risk INQ-003     explain one assessment (add --html to render the graph)
  python -m tradegraph screen "name"    screen a party name (full-text + vector + graph)
  python -m tradegraph diversion AM 8542  transshipment signal for a country and HS4
  python -m tradegraph query FILE|CYPHER  run a read-only Cypher query
  python -m tradegraph ask "question"   GraphRAG answer with citations (needs API key)
  python -m tradegraph mcp              serve the graph to AI agents over MCP (stdio)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config, store


def _print_table(rows: list[dict], max_width: int = 60) -> None:
    if not rows:
        print("(no rows)")
        return
    cols = list(rows[0])
    cells = [[_fmt(r.get(c), max_width) for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("  ".join("-" * w for w in widths))
    for row in cells:
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)))


def _fmt(value, width: int) -> str:
    if isinstance(value, float):
        value = f"{value:,.2f}"
    elif isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    value = "" if value is None else str(value)
    return value if len(value) <= width else value[:width - 1] + "…"


def cmd_fetch(args) -> None:
    from . import fetch_sanctions, fetch_trade
    fetch_sanctions.main([])
    fetch_trade.main([])


def cmd_build(args) -> None:
    from . import build
    build.build(Path(args.store), config.INQUIRIES_PATH)


def cmd_embed(args) -> None:
    from . import embed
    embed.embed_store(Path(args.store), fake=args.fake)


def cmd_stats(args) -> None:
    with store.session(args.store) as db:
        _print_table(store.rows(db, "MATCH (n) UNWIND labels(n) AS label "
                                    "RETURN label, count(*) AS nodes ORDER BY nodes DESC"))
        print()
        _print_table(store.rows(db, "MATCH ()-[r]->() RETURN type(r) AS relationship, "
                                    "count(*) AS count ORDER BY count DESC"))
        meta = store.rows(db, "MATCH (m:Meta {key: 'embedding'}) RETURN m.model AS model, "
                              "m.dim AS dim, m.fake AS fake")
        print("\nembeddings:", meta[0] if meta else "none (run `python -m tradegraph embed`)")


def cmd_inquiries(args) -> None:
    from . import risk
    with store.session(args.store) as db:
        ids = [r["id"] for r in store.rows(db, "MATCH (i:Inquiry) RETURN i.id AS id ORDER BY id")]
        out = []
        for iid in ids:
            a = risk.assess(db, iid)
            out.append({"inquiry": iid, "buyer": a["buyer"]["name"],
                        "hs4": a["product"]["hs4"], "ship_to": a["ship_to"]["iso2"],
                        "score": a["score"], "verdict": a["verdict"],
                        "signals": ", ".join(s["signal"] for s in a["signals"])})
        _print_table(out)


def cmd_risk(args) -> None:
    from . import risk
    with store.session(args.store) as db:
        a = risk.assess(db, args.inquiry)
        if args.json:
            print(json.dumps(a, indent=2, ensure_ascii=False, default=str))
        else:
            inq = a["inquiry"]
            print(f"{inq['id']}  {inq['subject']}")
            print(f"buyer: {a['buyer']['name']} (synthetic)  product: HS {a['product']['hs4']} "
                  f"{a['product']['description']}  ship to: {a['ship_to']['name']}")
            print(f"\nVERDICT: {a['verdict']}   score {a['score']}/100\n")
            for s in a["signals"]:
                flag = "HARD STOP " if s["hard_stop"] else ""
                print(f"  [{s['signal']:<11}] +{s['points']:<3} {flag}{s['detail']}")
                if s.get("evidence"):
                    print(f"  {'':<17}source: {s['evidence']}")
            if a["name_candidates"]:
                print("\nclosest names in the graph:")
                for c in a["name_candidates"]:
                    print(f"  {c['similarity']:.2f}  {c['name']}  sanctioned={c['sanctioned']}  "
                          f"[{'+'.join(c['channels'])}]")
        if args.html:
            path = risk.render_html(db, args.inquiry, args.html)
            print(f"\n[graph] wrote {path}")


def cmd_screen(args) -> None:
    from . import risk
    with store.session(args.store) as db:
        cands = risk.screen(db, args.name, args.country, limit=args.k)
        _print_table([{k: c[k] for k in ("similarity", "name", "sanctioned", "programs",
                                         "countries", "channels", "url")} for c in cands])
        for c in cands[:1]:
            paths = risk.network_paths(db, c["id"], max_hops=2)
            if paths:
                print(f"\nnetwork around '{c['name']}':")
                for p in paths:
                    print("  " + risk.describe_path(p))


def cmd_diversion(args) -> None:
    from . import risk
    with store.session(args.store) as db:
        d = risk.diversion_signal(db, args.country, args.hs4)
        if not d:
            print("no data (country must be a transit country:",
                  ", ".join(config.TRANSIT_COUNTRIES), ")")
            return
        print(f"{args.country.upper()} -> RU/BY exports of HS {args.hs4} "
              f"({config.PRODUCTS.get(args.hs4, '')}), USD:")
        for y, v in sorted(d["series"].items()):
            print(f"  {y}  {v:>16,.0f}")
        print(f"baseline 2019-21: {d['baseline_2019_2021_usd']:,}  peak {d['peak_year']}: "
              f"{d['peak_usd']:,}  ratio {d['ratio']}x  flagged={d['flagged']}")


def cmd_query(args) -> None:
    text = args.cypher
    if Path(text).exists():
        text = Path(text).read_text(encoding="utf-8")
    params = json.loads(args.params) if args.params else {}
    with store.session(args.store) as db:
        _print_table(store.rows(db, text, params), max_width=args.width)


def cmd_ask(args) -> None:
    from . import ask
    ask.main(args.question, store_path=args.store, k=args.k, show_context=args.context)


def cmd_mcp(args) -> None:
    from . import mcp_server
    mcp_server.serve(args.store)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="tradegraph", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", default=str(config.STORE_PATH), help="Relate store path")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fetch").set_defaults(fn=cmd_fetch)
    sub.add_parser("build").set_defaults(fn=cmd_build)
    p = sub.add_parser("embed")
    p.add_argument("--fake", action="store_true", help="offline lexical vectors (tests only)")
    p.set_defaults(fn=cmd_embed)
    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    sub.add_parser("inquiries").set_defaults(fn=cmd_inquiries)
    p = sub.add_parser("risk")
    p.add_argument("inquiry")
    p.add_argument("--json", action="store_true")
    p.add_argument("--html", help="write an interactive evidence graph to this HTML file")
    p.set_defaults(fn=cmd_risk)
    p = sub.add_parser("screen")
    p.add_argument("name")
    p.add_argument("--country")
    p.add_argument("-k", type=int, default=5)
    p.set_defaults(fn=cmd_screen)
    p = sub.add_parser("diversion")
    p.add_argument("country")
    p.add_argument("hs4")
    p.set_defaults(fn=cmd_diversion)
    p = sub.add_parser("query")
    p.add_argument("cypher", help="Cypher text or a .cypher file")
    p.add_argument("--params", help="JSON parameters")
    p.add_argument("--width", type=int, default=60)
    p.set_defaults(fn=cmd_query)
    p = sub.add_parser("ask")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=8)
    p.add_argument("--context", action="store_true", help="print the retrieved graph context")
    p.set_defaults(fn=cmd_ask)
    sub.add_parser("mcp").set_defaults(fn=cmd_mcp)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
