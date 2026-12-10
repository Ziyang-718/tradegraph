"""MCP server: lets an AI agent (Claude Desktop, Claude Code, any MCP client) explore
the TradeGraph Relate store with Cypher and call the risk tools.

The store is opened READ-ONLY, so an agent can never modify the evidence graph.

  python -m tradegraph mcp            # stdio transport
"""
from __future__ import annotations

import json
from pathlib import Path

from mcp.server import MCPServer

from . import build, config, risk, store

MAX_ROWS = 200
INSTRUCTIONS = f"""TradeGraph is an export-compliance knowledge graph stored in Relate.
Use it to answer questions about sanctioned parties, their ownership/control networks,
dual-use trade flows through transit countries, and customer inquiries.

Graph model (Cypher, Neo4j dialect):
{build.__doc__.split('Graph model')[1].split('"""')[0].strip()}

Notes: Entity.sanctioned is a boolean. Entity.countries is a list of lowercase ISO2 codes.
EXPORTS.value is in EXPORTS.currency (USD for UN Comtrade, EUR for Eurostat; reporter 'EU').
Inquiries and buyers with synthetic=true are fictional demo data.
Prefer the dedicated tools (screen_party, assess_inquiry, diversion_signal) and use
run_cypher for anything else. Always cite the OpenSanctions URL of a party you mention."""

server = MCPServer(name="tradegraph", instructions=INSTRUCTIONS)
_store_path: Path = config.STORE_PATH


def _db():
    return store.connect(_store_path, read_only=True)


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, indent=1)


@server.tool(description="Return node labels, relationship types and counts of the graph.")
def graph_schema() -> str:
    db = _db()
    try:
        labels = store.rows(db, "MATCH (n) UNWIND labels(n) AS label "
                                "RETURN label, count(*) AS nodes ORDER BY nodes DESC")
        rels = store.rows(db, "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS count "
                              "ORDER BY count DESC")
        return _dump({"labels": labels, "relationships": rels})
    finally:
        db.close()


@server.tool(description="Run a read-only Cypher query on the TradeGraph store "
                         f"(at most {MAX_ROWS} rows are returned). `params` is a JSON object.")
def run_cypher(query: str, params: str = "{}") -> str:
    db = _db()
    try:
        result = store.rows(db, query, json.loads(params or "{}"))
        return _dump({"rows": result[:MAX_ROWS], "truncated": len(result) > MAX_ROWS})
    except Exception as exc:  # surface Cypher errors to the agent so it can retry
        return _dump({"error": str(exc)})
    finally:
        db.close()


@server.tool(description="Screen a company/person/vessel name against sanctioned parties "
                         "(full-text + vector search) and show its control network.")
def screen_party(name: str, country: str = "") -> str:
    db = _db()
    try:
        cands = risk.screen(db, name, country or None, limit=5)
        if cands:
            cands[0]["network"] = [risk.describe_path(p)
                                   for p in risk.network_paths(db, cands[0]["id"], max_hops=2)]
        return _dump(cands)
    finally:
        db.close()


@server.tool(description="Explainable risk assessment of a customer inquiry, e.g. 'INQ-003'.")
def assess_inquiry(inquiry_id: str) -> str:
    db = _db()
    try:
        return _dump(risk.assess(db, inquiry_id))
    finally:
        db.close()


@server.tool(description="Transshipment signal: exports of an HS4 heading from a transit "
                         "country (KZ, KG, AM, TR, AE, GE, UZ) to Russia/Belarus, pre vs post 2022.")
def diversion_signal(country: str, hs4: str) -> str:
    db = _db()
    try:
        return _dump(risk.diversion_signal(db, country, hs4) or {"error": "no data"})
    finally:
        db.close()


@server.tool(description="List customer inquiries (synthetic demo data).")
def list_inquiries() -> str:
    db = _db()
    try:
        return _dump(store.rows(db, "MATCH (i:Inquiry)-[:FROM_BUYER]->(b) RETURN i.id AS id, "
                                    "i.subject AS subject, b.name AS buyer, i.hs4 AS hs4, "
                                    "i.ship_to AS ship_to ORDER BY id"))
    finally:
        db.close()


def serve(store_path: str | Path | None = None) -> None:
    global _store_path
    _store_path = Path(store_path or config.STORE_PATH)
    server.run("stdio")


if __name__ == "__main__":
    serve()
