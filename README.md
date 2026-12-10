# TradeGraph: export-compliance screening on a Relate graph

> **Context, connected:** a sanctions list tells you *who* is listed. TradeGraph tells you
> *how your customer is connected* to someone who is listed, and *where your goods are
> likely to go next*.

Exporters of electronics and other dual-use goods screen buyers against sanctions lists
before they quote. A list lookup misses the two patterns that cause most real violations:

1. **Hidden control.** The buyer is not listed, but its shareholder, director or parent is.
2. **Diversion through a transit hub.** The buyer is in Kazakhstan, Armenia, Kyrgyzstan,
   Turkey or the UAE, and that country's re-exports of the same goods to Russia exploded
   after 2022.

TradeGraph puts sanctioned parties, their ownership and control links, sanctions programs,
dual-use trade flows and customer inquiries into **one embedded Relate graph**, and answers
"should we quote this inquiry?" with a verdict, a score and the **graph paths that justify
it**. AI agents can explore the same graph through an MCP server.

![INQ-003 evidence graph](docs/img/inq-003-graph.png)

*INQ-003: a (synthetic) Kazakh distributor asks for integrated circuits. It is not on any
list, but its declared shareholder is a sanctioned Russian radio-electronics company, and
Kazakhstan's exports of HS 8542 to Russia jumped 76x after 2022. Verdict: DECLINE.*

---

## Quick start (no API key needed)

Requires Python 3.10+.

```bash
git clone <this repo> tradegraph && cd tradegraph
./scripts/run_demo.sh          # creates .venv, installs requirements, runs the demo
```

or step by step:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python -m tradegraph stats                 # what is in the store
python -m tradegraph inquiries             # assess the 5 demo inquiries
python -m tradegraph risk INQ-003 --html out/INQ-003.html   # explain one, render the graph
python -m tradegraph screen "Sovcomflot"   # screen a name, walk its network
python -m tradegraph diversion AM 8542     # transshipment signal: Armenia, ICs
python -m tradegraph query queries/03_diversion_hubs.cypher
python -m pytest -q                        # 14 smoke tests against the committed store
```

The committed store `data/tradegraph/` already contains everything, including the
embedding vectors, so all of the above runs offline. Only `ask` (LLM answer), the vector
channel of `screen` for new free-text queries, and rebuilding the embeddings need a key
(see [Models and API keys](#models-and-api-keys)).

Expected output of `python -m tradegraph inquiries`:

```
inquiry  buyer                                           hs4   ship_to  score  verdict
INQ-001  Nordlicht Automation GmbH                       8536  DE       10     PROCEED
INQ-002  MPK Milandr Microelectronic Production Complex  8542  RU       100    DECLINE
INQ-003  Steppe Components LLP                           8542  KZ       90     DECLINE
INQ-004  Ararat Trade Solutions LLC                      8542  AM       45     MANUAL_REVIEW
INQ-005  Gulf Horizon Marine FZE                         8526  AE       45     MANUAL_REVIEW
```

---

## How we use Relate, and why

Relate is the only database in this project. There is no Chroma, no SQLite, no Neo4j
server: parties, sanctions, ownership links, trade flows, inquiries **and the embedding
vectors** all live in one embedded Relate store that ships inside the repository.

| Relate capability | Where TradeGraph uses it |
|---|---|
| Embedded Python library (`relate-db`) | Every command opens the store in-process: `relate.connect("data/tradegraph")` ([store.py](tradegraph/store.py)) |
| Cypher with `UNWIND` batches, `MERGE`, `EXISTS {}` subqueries | Building 31k nodes / 119k relationships in about 20 s ([build.py](tradegraph/build.py)) |
| Quantified path patterns, `ANY SHORTEST (...)-[:OWNS\|DIRECTS\|...]-{1,3}(...)` | Finding the shortest control path from a buyer to any sanctioned party ([risk.py](tradegraph/risk.py)) |
| `CREATE FULLTEXT INDEX` + `db.index.fulltext.queryNodes` | Fuzzy name screening across names and aliases in many scripts |
| `CREATE VECTOR INDEX` + the `SEARCH` clause | Semantic name screening and GraphRAG seeding with multilingual embeddings stored on the `Entity` nodes ([embed.py](tradegraph/embed.py)) |
| Range indexes | `Entity.id`, `Country.iso2`, `Program.key`, `Product.hs4`, `Inquiry.id` |
| `read_only=True` connections | The MCP server, the CLI query commands and the tests can never modify the evidence |
| `relate.viz` (neo4j-viz) | `risk --html` renders the evidence sub-graph of an assessment |

**Why a graph at all?** Every question in this domain is a relationship question: *who owns
whom*, *who is designated under which program by which authority*, *which country ships
which product to which other country*. In SQL, the 1-to-3-hop "is this buyer within three
ownership/control links of a sanctioned party?" check is a recursive CTE over a union of link
tables; in Relate it is one Cypher pattern. GraphRAG works the same way: seed with the
vector index, then expand along real relationships, so the LLM only sees connected facts.

**Why Relate specifically (embedded):** the compliance check runs where the quote is
written, often on a laptop, with no server to operate. The whole graph (~18 MB on disk)
is a folder that can be versioned with git, copied to an air-gapped machine, or handed to
an AI agent over MCP.

### Storage mode: directory store (`data/tradegraph/`)

We use Relate's **directory** storage mode on purpose:

* **Persistent and inspectable.** Judges get the exact store we built. Data is in
  Parquet checkpoints (`nodes/*.parquet`, `relationships/*.parquet`) plus a write-ahead log,
  with `manifest.json` and `.relate/schema/schema.cypher` describing parts and indexes.
  The Parquet files can even be read with pandas or DuckDB without Relate.
* **Small enough for git.** Parquet compression keeps 31k nodes, 119k relationships and
  15.7k 256-dimension vectors at about 18 MB. In our tests the same graph without vectors
  took 83 MB as a single-file store versus 14 MB as a directory store.
* **Reproducible.** `python -m tradegraph build` recreates it from the committed source
  extracts in `data/sources/` in about 20 seconds.
* In-memory mode was ruled out because the store must persist for judges; the
  single-file mode was ruled out because of the size above.

The two `.relate.lock` files inside the store are static role markers that Relate needs to
open a store read-only, so they are committed; only the transient `.relate.writer` files
are git-ignored.

---

## Graph model

```mermaid
graph LR
  I[Inquiry] -->|FROM_BUYER| B[Entity: buyer]
  I -->|FOR_PRODUCT| P[Product HS4]
  I -->|SHIP_TO| C[Country]
  B -.->|OWNS / DIRECTS / LINKED_TO / REPRESENTS / FAMILY_OF| E[Entity]
  E -->|SANCTIONED_UNDER| G[Program]
  G -->|ISSUED_BY| A[Country: authority]
  E -->|LOCATED_IN| C2[Country]
  C -->|EXPORTS hs4, year, value| R[Country: RU/BY]
  S[Country: CN/DE/US/EU] -->|EXPORTS| C
```

| Label | Count | Key properties |
|---|---:|---|
| `Entity` | 30,803 | `id`, `name`, `aliases`, `schema` (Company, Person, Vessel ...), `countries`, `sanctioned`, `url`, `embedding` |
| `Program` | 228 | `program_id`, `name`, `authority`, `issuer` |
| `Country` | 168 | `iso2`, `name`, `role` (source / transit / sanctioned / other) |
| `Product` | 10 | `hs4`, `description`, `dual_use` |
| `Inquiry` | 5 | `subject`, `message`, `hs4`, `ship_to`, `synthetic` |

| Relationship | Count | Meaning |
|---|---:|---|
| `SANCTIONED_UNDER` | 75,818 | party designated under a program (with `start_date`) |
| `LOCATED_IN` | 33,607 | party to country |
| `OWNS` / `DIRECTS` / `LINKED_TO` / `REPRESENTS` / `FAMILY_OF` | 6,877 | control and association links from OpenSanctions |
| `EXPORTS` | 2,594 | annual exports of one HS4 heading, `value` in `currency` |
| `ISSUED_BY` | 228 | program to issuing country |
| `FROM_BUYER` / `FOR_PRODUCT` / `SHIP_TO` | 15 | inquiry structure |

---

## How an inquiry is assessed

`python -m tradegraph risk INQ-003` combines five graph signals:

| Signal | How it is computed in the graph | Points |
|---|---|---:|
| destination | `(:Inquiry)-[:SHIP_TO]->(:Country)` is RU, BY, IR, KP, SY or CU | hard stop |
| name_match | full-text index + vector index candidates, re-ranked by a token-weighted name similarity (generic words like "Components" count little); similarity >= 0.85 to a sanctioned party | hard stop |
| network | `ANY SHORTEST` path of 1-3 `OWNS/DIRECTS/LINKED_TO/...` hops from the buyer to a sanctioned party | 45 / 35 / 20 |
| diversion | ship-to country is a transit hub and its exports of the same HS4 to RU/BY rose >= 5x from the 2019-21 average (floor $100k) to the post-2022 peak | 25-35 |
| dual_use | HS4 heading is on the Common High Priority list | 10 |

Verdict: any hard stop or score >= 60 means DECLINE, 30-59 means MANUAL_REVIEW, below 30
means PROCEED. Every signal prints its evidence (OpenSanctions URL or UN Comtrade series),
and `--html` renders the sub-graph behind it.

---

## AI agents: MCP server

```bash
python -m tradegraph mcp      # stdio MCP server over the store, opened read-only
```

Tools: `graph_schema`, `run_cypher` (read-only), `screen_party`, `assess_inquiry`,
`diversion_signal`, `list_inquiries`. The server instructions include the graph model, so an
agent can write its own Cypher.

Claude Desktop: copy [mcp/claude_desktop_config.example.json](mcp/claude_desktop_config.example.json)
into `claude_desktop_config.json` and fix the two paths. Claude Code:

```bash
claude mcp add tradegraph -- "$PWD/.venv/bin/python" -m tradegraph mcp
```

Then ask, for example: *"Which unlisted companies are owned by a sanctioned Russian
shipping company? Show the path and the OpenSanctions links."*

---

## GraphRAG: `ask`

```bash
python -m tradegraph ask "Should we ship integrated circuits to Steppe Components in Kazakhstan (INQ-003)? Why?"
```

1. **Seed** with the Relate vector index and the full-text index, plus any inquiry id,
   country or HS4 code in the question.
2. **Expand** along graph relationships: control paths, programs, transit trade series.
3. **Cite**: each fact becomes a numbered line with its source URL.
4. **Write**: the LLM answers only from those facts, citing `[n]`.

Without an LLM key it prints the retrieved graph facts instead of failing.

---

## Showcase queries (`queries/`)

| File | Question it answers |
|---|---|
| `01_hidden_ownership.cypher` | Which unlisted companies are owned or directed by a sanctioned party? |
| `02_control_chains.cypher` | Longest ownership chains between sanctioned parties |
| `03_diversion_hubs.cypher` | Which transit countries' dual-use exports to RU/BY grew most, 2021 vs 2023? |
| `04_supply_chain_path.cypher` | Who feeds Armenia's IC re-exports to Russia (source to hub to destination)? |
| `05_sanctions_coverage_gaps.cypher` | Parties sanctioned by the US but not by the EU, among those with control links |
| `06_inquiry_explain.cypher` | Everything the risk engine looks at for one inquiry (`--params '{"id":"INQ-003"}'`) |

Run any of them with `python -m tradegraph query queries/<file>`.

---

## Models and API keys

Only `embed` and `ask` call a model. The provider is **SiliconFlow** (OpenAI-compatible;
any OpenAI-compatible endpoint works by changing the base URLs).

| Purpose | Default model | Variable |
|---|---|---|
| Entity and query embeddings | `Qwen/Qwen3-Embedding-0.6B`, 256 dimensions | `EMBED_MODEL`, `EMBED_DIM` |
| Answer generation for `ask` | `Qwen/Qwen2.5-7B-Instruct` | `LLM_MODEL` |

Put your key in `.env` at the repository root:

```bash
cp .env.example .env
# edit .env:  SILICONFLOW_API_KEY=sk-...
```

No key is committed to this repository.

---

## Rebuilding from scratch

```bash
python -m tradegraph fetch    # OpenSanctions FtM (~390 MB download) + UN Comtrade + Eurostat
python -m tradegraph build    # data/sources/* -> data/tradegraph/ (about 20 s)
python -m tradegraph embed    # 15.7k entity vectors + VECTOR INDEX (needs a key)
```

`embed --fake` writes deterministic lexical vectors instead (tests only, no key).

---

## Data

| Source | What | License |
|---|---|---|
| [OpenSanctions](https://www.opensanctions.org/datasets/sanctions/) `sanctions` collection, FollowTheMoney format | parties from RU, BY, IR, KP plus everything they are linked to, with Ownership, Directorship, UnknownLink, Representation, Family and Sanction records | CC BY-NC 4.0 (non-commercial) |
| [UN Comtrade](https://comtradeplus.un.org/) public API | annual exports, 2019-2024, of 10 dual-use HS4 headings: CN/DE/US to 7 transit hubs and to RU/BY, and transit hubs to RU/BY | UN Comtrade terms |
| [Eurostat Comext](https://ec.europa.eu/eurostat/comext/) DS-045409 | EU-27 exports of the same headings to the same partners (EUR) | Eurostat reuse policy |
| `data/inquiries.json` | **5 synthetic inquiries** | MIT |

**About the synthetic data.** The five inquiries and their buyers (Nordlicht Automation,
Steppe Components, Ararat Trade Solutions, Gulf Horizon Marine, and the INQ-002 buyer
record) are fictional and marked `synthetic: true` in the graph. Their "declared" ownership
links simulate a buyer's KYC answers and say nothing about the real parties they point to.
No customer or personal data is used.

**Not legal advice.** Results are screening leads that a compliance officer must verify.

---

## Project structure

```
tradegraph/
  config.py           paths, model settings, countries, HS4 list, FtM mapping
  fetch_sanctions.py  OpenSanctions FtM -> data/sources/opensanctions_subset.jsonl.gz
  fetch_trade.py      UN Comtrade + Eurostat -> data/sources/trade_flows.jsonl
  build.py            sources -> Relate store (nodes, relationships, indexes)
  embed.py            embeddings -> Entity.embedding + VECTOR INDEX
  risk.py             screening, control paths, diversion signal, verdicts, HTML graph
  ask.py              GraphRAG with citations
  mcp_server.py       read-only MCP server for AI agents
  store.py            Relate connection helpers
  __main__.py         CLI
data/
  tradegraph/         the committed Relate store (directory mode)
  sources/            normalized source extracts the store is built from
  inquiries.json      synthetic inquiries
queries/              showcase Cypher
scripts/run_demo.sh   one-command demo
tests/test_smoke.py   smoke tests
```

---

## Prior work, third-party tools and AI use

* **Reused code.** The HTTP helper and the UN Comtrade / Eurostat / OpenSanctions download
  logic were adapted from our earlier prototype "TradeDesk" (an inquiry and quoting
  tool). TradeDesk used SQLite and Chroma; it had no graph, no
  ownership links, no transit-trade layer, no Relate, no MCP server. Everything about the
  graph (data model, FtM relationship extraction, build, path-based risk engine, diversion
  signal, GraphRAG, MCP server, queries, tests) was written for this hackathon.
* **Third-party libraries:** relate-db (Apache-2.0), mcp (MIT), neo4j-viz (Apache-2.0),
  python-dotenv (BSD), pytest (MIT).
* **AI tools.** Code and documentation were written with the help of Claude (Anthropic) as a
  coding assistant; we reviewed, ran and tested everything. At runtime the project calls
  SiliconFlow-hosted Qwen models for embeddings and for `ask`.

Not affiliated with or endorsed by Neo4j.

## License

Code: [MIT](LICENSE). Data: see the table above (OpenSanctions data is CC BY-NC 4.0).
