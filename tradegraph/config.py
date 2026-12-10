"""Paths, constants and environment configuration shared by every module."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SOURCES_DIR = DATA_DIR / "sources"      # normalized, committed source extracts
RAW_DIR = DATA_DIR / "raw"              # large downloads (gitignored)
CACHE_DIR = DATA_DIR / "cache"          # embedding cache (gitignored)
STORE_PATH = Path(os.environ.get("TRADEGRAPH_STORE", DATA_DIR / "tradegraph"))
INQUIRIES_PATH = DATA_DIR / "inquiries.json"


def load_env() -> None:
    """Load a .env file from the repository root if python-dotenv is installed.

    Without python-dotenv the variables can still be exported in the shell.
    """
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        # Minimal fallback parser: KEY=VALUE lines, '#' comments.
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        return
    load_dotenv(env_file, override=False)


load_env()

# ---------------------------------------------------------------------------
# Model configuration (any OpenAI-compatible endpoint works)
# ---------------------------------------------------------------------------
API_KEY = os.environ.get("SILICONFLOW_API_KEY", "")
EMBED_API_KEY = os.environ.get("EMBED_API_KEY") or API_KEY
EMBED_BASE_URL = os.environ.get("EMBED_BASE_URL", "https://api.siliconflow.cn/v1")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "Qwen/Qwen3-Embedding-0.6B")
EMBED_DIM = int(os.environ.get("EMBED_DIM", "256"))
LLM_API_KEY = os.environ.get("LLM_API_KEY") or API_KEY
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.siliconflow.cn/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "Qwen/Qwen2.5-7B-Instruct")

# ---------------------------------------------------------------------------
# Domain scope
# ---------------------------------------------------------------------------
# Countries whose sanctioned parties seed the graph (ISO2, lowercase as in FtM).
FOCUS_COUNTRIES = ["ru", "by", "ir", "kp"]

# Country roles used by the trade layer and the risk engine.
SOURCE_COUNTRIES = {"CN": "CHN", "DE": "DEU", "US": "USA"}
TRANSIT_COUNTRIES = {"KZ": "KAZ", "KG": "KGZ", "AM": "ARM", "TR": "TUR",
                     "AE": "ARE", "GE": "GEO", "UZ": "UZB"}
SANCTIONED_COUNTRIES = {"RU": "RUS", "BY": "BLR"}
HIGH_RISK_DESTINATIONS = {"RU", "BY", "IR", "KP", "SY", "CU"}

COUNTRY_NAMES = {
    "CN": "China", "DE": "Germany", "US": "United States", "KZ": "Kazakhstan",
    "KG": "Kyrgyzstan", "AM": "Armenia", "TR": "Turkey", "AE": "United Arab Emirates",
    "GE": "Georgia", "UZ": "Uzbekistan", "RU": "Russia", "BY": "Belarus",
    "IR": "Iran", "KP": "North Korea", "SY": "Syria", "CU": "Cuba",
}

# HS4 headings drawn from the EU/US/UK/JP "Common High Priority" dual-use list:
# items found in Russian weapons systems that are prone to diversion.
PRODUCTS = {
    "8542": "Electronic integrated circuits",
    "8541": "Semiconductor devices (diodes, transistors)",
    "8532": "Electrical capacitors",
    "8517": "Telephone sets and telecom equipment",
    "8471": "Automatic data-processing machines (computers)",
    "8473": "Parts and accessories of computers",
    "8526": "Radar, radio navigation and remote control apparatus",
    "8536": "Electrical switching and connecting apparatus (<1000 V)",
    "9013": "Lasers and other optical devices",
    "9014": "Direction-finding compasses and navigational instruments",
}
TRADE_YEARS = list(range(2019, 2025))

# Party schemas from FollowTheMoney that become :Entity nodes.
PARTY_SCHEMAS = {"Person", "Organization", "Company", "LegalEntity", "Vessel", "Airplane"}
# Only these party schemas get an embedding (keeps the committed store small;
# persons are still found through the full-text index).
EMBED_SCHEMAS = {"Organization", "Company", "LegalEntity", "Vessel", "Airplane"}

# FtM relationship schema -> (source property, target property, graph relationship type)
LINK_SCHEMAS = {
    "Ownership": ("owner", "asset", "OWNS"),
    "Directorship": ("director", "organization", "DIRECTS"),
    "Family": ("person", "relative", "FAMILY_OF"),
    "Associate": ("person", "associate", "ASSOCIATE_OF"),
    "UnknownLink": ("subject", "object", "LINKED_TO"),
    "Membership": ("member", "organization", "MEMBER_OF"),
    "Representation": ("agent", "client", "REPRESENTS"),
    "Employment": ("employee", "employer", "EMPLOYED_BY"),
    "Succession": ("predecessor", "successor", "SUCCEEDED_BY"),
}
LINK_TYPES = sorted({t for _, _, t in LINK_SCHEMAS.values()})
