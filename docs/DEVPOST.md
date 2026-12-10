# Devpost submission text (copy into the form)

**Project name:** TradeGraph

**Tagline (short):** Export-compliance screening that follows the ownership paths and trade
routes a sanctions list can't see, in one embedded Relate graph.

**GitHub:** https://github.com/<owner>/tradegraph (topics: `relate`, `relate-neo4j-hackathon`)

**Video:** <YouTube or Vimeo link, public, 1-2 minutes>

**Built with:** relate, cypher, python, mcp, opensanctions, un-comtrade, eurostat,
qwen, siliconflow, neo4j-viz

---

## Inspiration

We build tools for small exporters of electronic components. Before quoting, they check
the buyer against sanctions lists. That check is a string lookup, but violations rarely look
like a listed name. They look like a newly founded distributor in Almaty whose shareholder
is a sanctioned Russian radio-electronics company, or a trading company in Yerevan buying
integrated circuits in a country whose IC exports to Russia went from almost zero to $15.9M
in two years. Both are relationship questions, so we wanted the answer to come from a
graph.

## What it does

TradeGraph loads the parties, sanctions programs and ownership/control links from
OpenSanctions (30,798 parties, 6,877 links, 75,818 designations), dual-use trade flows from
UN Comtrade and Eurostat, and customer inquiries into one embedded Relate store. For each
inquiry it returns a verdict (PROCEED / MANUAL_REVIEW / DECLINE), a score and the evidence:

* **Name match:** full-text plus vector index over names and aliases in several scripts
* **Hidden control:** the shortest 1-3 hop `OWNS/DIRECTS/LINKED_TO` path from the buyer to a
  sanctioned party
* **Diversion:** whether the ship-to country's exports of the same HS4 heading to
  Russia/Belarus exploded after 2022 (Armenia ICs: 158x, Kazakhstan ICs: 76x)
* **Destination and dual-use flags**

`risk --html` renders the evidence sub-graph. `ask` answers questions with GraphRAG and
numbered citations. A read-only MCP server lets Claude or any MCP agent explore the graph
with Cypher and call the same risk tools.

## How we built it

* Python, with `relate-db` as the only database. Entities, programs, countries, products,
  inquiries, trade flows and the embedding vectors all live in one directory-mode store
  (Parquet + WAL, about 18 MB) that is committed to the repo so judges can inspect it.
* OpenSanctions FollowTheMoney records become nodes and typed relationships; Comtrade and
  Eurostat rows become `(:Country)-[:EXPORTS {hs4, year, value}]->(:Country)`.
* Relate features used: Cypher with UNWIND batches, quantified path patterns
  (`ANY SHORTEST ... {1,3}`), full-text index, vector index with the `SEARCH` clause, range
  indexes, read-only connections, and `relate.viz` for the evidence graphs.
* Embeddings: Qwen3-Embedding-0.6B (256 dims) via SiliconFlow; answers: Qwen2.5-7B-Instruct.
* MCP server built on the official `mcp` Python SDK, opening the store read-only.

## Challenges we ran into

* Name screening: plain fuzzy matching flagged "Steppe Components" as "IQ Components". We
  combined Relate's full-text and vector candidates with a token-weighted similarity that
  discounts generic business words.
* Store size: the first single-file build was 83 MB before vectors. Switching to the
  directory mode (Parquet) brought the whole graph with vectors to about 18 MB.
* Trade baselines near zero produce absurd growth ratios, so the diversion signal uses a
  pre-invasion average with a $100k floor.

## Accomplishments that we're proud of

* A real ownership chain surfaces automatically: a buyer declaring a Cyprus shareholder is
  two hops from Sovcomflot, a sanctioned Russian shipping group.
* Real trade data reproduces the well-documented transit-hub pattern, straight from Cypher.
* Clone-and-run: everything except the LLM answer works offline from the committed store,
  with 14 smoke tests.

## What we learned

Most compliance questions become one Cypher pattern once the data is a graph, and an
embedded graph is small enough to ship inside a git repository and hand to an AI agent.

## What's next

Company-registry data (GLEIF, national registries) for real buyer ownership, vessel and
port-call links for maritime cases, and an inquiry inbox UI on top of the same store.

## Prior work, third-party tools and AI use (required disclosure)

* We reused our own download helpers for UN Comtrade, Eurostat and OpenSanctions from an
  earlier prototype (TradeDesk, which used SQLite and Chroma and had no graph). The graph
  model, FtM relationship extraction, Relate store, risk engine, GraphRAG, MCP server,
  queries and tests were built during the hackathon.
* Libraries: relate-db, mcp, neo4j-viz, python-dotenv, pytest.
* Data: OpenSanctions (CC BY-NC 4.0), UN Comtrade, Eurostat Comext. Inquiries and buyers
  are synthetic.
* AI: Claude (Anthropic) was used as a coding and writing assistant; we reviewed and tested
  everything. At runtime the project calls Qwen models on SiliconFlow.
* Not affiliated with or endorsed by Neo4j.
