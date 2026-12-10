"""Fetch the trade flows used for the diversion (transshipment) signal.

Three groups of flows, for the dual-use HS4 headings in config.PRODUCTS:
  1. source -> transit      China / Germany / USA exporting to Kazakhstan, Kyrgyzstan,
                            Armenia, Turkey, UAE, Georgia, Uzbekistan
  2. transit -> sanctioned  the same transit countries exporting to Russia / Belarus
  3. source -> sanctioned   direct exports, as a baseline
plus the EU-27 view of groups 1 and 3 from Eurostat Comext as a cross-check.

Sources (no API key needed):
  UN Comtrade public preview API   https://comtradeapi.un.org/public/v1/preview/  (USD)
  Eurostat Comext DS-045409        https://ec.europa.eu/eurostat/api/comext/...   (EUR)
Set COMTRADE_API_KEY to use the keyed Comtrade endpoint instead of the preview.

Output: data/sources/trade_flows.jsonl, one normalized flow per line.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from . import config
from .http import build_url, get_json

OUT_PATH = config.SOURCES_DIR / "trade_flows.jsonl"
COMTRADE = "https://comtradeapi.un.org"
EUROSTAT = "https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data/DS-045409"

# UN M49 codes as used by Comtrade (note: USA reports as 842, not 840).
M49 = {"CN": 156, "DE": 276, "US": 842, "KZ": 398, "KG": 417, "AM": 51, "TR": 792,
       "AE": 784, "GE": 268, "UZ": 860, "RU": 643, "BY": 112}
M49_TO_ISO2 = {v: k for k, v in M49.items()}
M49_TO_ISO2[840] = "US"


def comtrade(reporters: list[str], partners: list[str], years: list[int]) -> list[dict]:
    key = os.environ.get("COMTRADE_API_KEY")
    path = "data/v1/get" if key else "public/v1/preview"
    params = {
        "reporterCode": ",".join(str(M49[c]) for c in reporters),
        "partnerCode": ",".join(str(M49[c]) for c in partners),
        "partner2Code": 0, "customsCode": "C00", "motCode": 0,
        "cmdCode": ",".join(config.PRODUCTS), "flowCode": "X",
        "period": ",".join(str(y) for y in years),
    }
    url = build_url(f"{COMTRADE}/{path}/C/A/HS", params)
    headers = {"Ocp-Apim-Subscription-Key": key} if key else None
    print(f"[comtrade] {','.join(reporters)} -> {','.join(partners)} {years}")
    data = get_json(url, headers=headers)
    rows = data.get("data") or []
    if not key and len(rows) >= 500:
        print("  [warn] preview limit of 500 rows reached; split the query")
    out = []
    for r in rows:
        rep, par = M49_TO_ISO2.get(r.get("reporterCode")), M49_TO_ISO2.get(r.get("partnerCode"))
        if not rep or not par or r.get("primaryValue") is None:
            continue
        out.append({
            "source": "UN Comtrade", "reporter": rep, "partner": par, "flow": "export",
            "hs4": str(r.get("cmdCode")), "year": int(r.get("refYear") or r.get("period")),
            "value": float(r["primaryValue"]), "currency": "USD",
            "net_kg": r.get("netWgt"),
            "url": "https://comtradeplus.un.org/TradeFlow",
        })
    time.sleep(1.5)  # be polite to the public endpoint
    return out


def eurostat(partners: list[str], years: list[int]) -> list[dict]:
    params = {
        "format": "JSON", "lang": "en", "freq": "A", "reporter": "EU27_2020",
        "partner": partners, "product": list(config.PRODUCTS), "flow": "2",
        "indicators": "VALUE_IN_EUROS", "time": [str(y) for y in years],
    }
    print(f"[eurostat] EU27 -> {','.join(partners)} {years}")
    js = get_json(build_url(EUROSTAT, params), timeout=180)
    ids, sizes, dims = js["id"], js["size"], js["dimension"]
    cats = []
    for d in ids:
        index = dims[d]["category"]["index"]
        cats.append(index if isinstance(index, list) else
                    [k for k, _ in sorted(index.items(), key=lambda kv: kv[1])])
    strides = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]
    values = js.get("value", {})
    if isinstance(values, list):
        values = {str(i): v for i, v in enumerate(values) if v is not None}
    out = []
    for flat, val in values.items():
        rec = {d: cats[i][(int(flat) // strides[i]) % sizes[i]] for i, d in enumerate(ids)}
        out.append({
            "source": "Eurostat Comext", "reporter": "EU", "partner": rec["partner"],
            "flow": "export", "hs4": rec["product"], "year": int(rec["time"]),
            "value": float(val), "currency": "EUR", "net_kg": None,
            "url": "https://ec.europa.eu/eurostat/comext/newxtweb/",
        })
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Fetch dual-use trade flows (Comtrade + Eurostat)")
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    ap.add_argument("--skip-eurostat", action="store_true")
    args = ap.parse_args(argv)

    sources = list(config.SOURCE_COUNTRIES)
    transit = list(config.TRANSIT_COUNTRIES)
    sanctioned = list(config.SANCTIONED_COUNTRIES)
    years = config.TRADE_YEARS
    flows: list[dict] = []
    for year in years:                                  # groups 1 + 3
        flows += comtrade(sources, transit + sanctioned, [year])
    for year in years:                                  # group 2
        flows += comtrade(transit, sanctioned, [year])
    if not args.skip_eurostat:
        flows += eurostat(transit + sanctioned, years)

    # Deduplicate on the natural key, keeping the last value seen.
    uniq = {(f["source"], f["reporter"], f["partner"], f["hs4"], f["year"]): f for f in flows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        for f in sorted(uniq.values(), key=lambda f: (f["source"], f["reporter"], f["partner"],
                                                       f["hs4"], f["year"])):
            fh.write(json.dumps(f, ensure_ascii=False) + "\n")
    print(f"[saved] {args.out}: {len(uniq)} flows")


if __name__ == "__main__":
    main()
