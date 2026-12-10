# Demo video script (target 1:50, hard limit 2:00)

Record a terminal (large font, dark theme) plus a browser tab. Run everything once before
recording so the venv exists. Narration is in quotes.

| Time | Screen | Narration |
|---|---|---|
| 0:00-0:12 | Title card: "TradeGraph: context, connected for export compliance" | "Exporters screen buyers against sanctions lists. But real violations rarely match a listed name: they hide behind a shareholder, or behind a transit country." |
| 0:12-0:25 | `python -m tradegraph stats` | "TradeGraph puts 30,000 sanctioned parties, their ownership links, 228 sanctions programs and real UN Comtrade trade flows into one embedded Relate graph. It's a folder in the repo." |
| 0:25-0:38 | `python -m tradegraph inquiries` | "Five incoming inquiries. One clean German buyer, one obvious Russian one, and three that a list lookup would pass." |
| 0:38-1:05 | `python -m tradegraph risk INQ-003 --html out/INQ-003.html`, then open the HTML | "Steppe Components in Kazakhstan is not on any list. But one Cypher shortest-path query finds its shareholder is a sanctioned Russian radio-electronics company. And Kazakhstan's IC exports to Russia went up 76 times after 2022. Decline, with the evidence graph." |
| 1:05-1:20 | `python -m tradegraph risk INQ-005` | "Two hops this time: a Dubai ship manager, owned by a Cyprus holding, owned by Sovcomflot. Flagged for review." |
| 1:20-1:40 | Claude Desktop with the TradeGraph MCP server: ask "Which unlisted companies are owned by Sovcomflot? Give links." | "Agents get the same graph over MCP, read-only. Claude writes its own Cypher against Relate and cites OpenSanctions." |
| 1:40-1:50 | `python -m tradegraph ask "...INQ-003..."` showing [n] citations | "And GraphRAG answers in plain language, seeded by Relate's vector index and grounded in graph paths. Clone it, run one script, no server." |

Tips: keep each command pre-typed (shell history), trim waits in editing, upload to YouTube
as Public or Unlisted so judges can watch without logging in.
