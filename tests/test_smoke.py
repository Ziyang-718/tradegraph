"""Smoke tests against the committed Relate store (data/tradegraph/).

Run: python -m pytest -q
Set TRADEGRAPH_TEST_REBUILD=1 to also rebuild a store from data/sources/ into a
temporary directory (about 30 seconds, no network or API key needed).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from tradegraph import build, config, embed, risk, store


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    if os.environ.get("TRADEGRAPH_TEST_REBUILD"):
        path = tmp_path_factory.mktemp("store") / "tradegraph"
        build.build(path, config.INQUIRIES_PATH)
        embed.embed_store(path, fake=True)
        return path
    # Copy the committed store so tests never touch the original.
    path = tmp_path_factory.mktemp("store") / "tradegraph"
    shutil.copytree(config.STORE_PATH, path,
                    ignore=shutil.ignore_patterns(".relate.writer"))
    return path


@pytest.fixture(scope="session")
def db(db_path):
    conn = store.connect(db_path, read_only=True)
    yield conn
    conn.close()


def test_store_has_core_labels(db):
    labels = {r["label"]: r["n"] for r in store.rows(
        db, "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n")}
    assert labels["Entity"] > 20000
    assert labels["Program"] > 100
    assert labels["Product"] == len(config.PRODUCTS)
    assert labels["Inquiry"] == 5


def test_relationships_exist(db):
    types = {r["t"] for r in store.rows(db, "MATCH ()-[r]->() RETURN DISTINCT type(r) AS t")}
    assert {"OWNS", "SANCTIONED_UNDER", "EXPORTS", "LOCATED_IN", "FROM_BUYER"} <= types


def test_store_is_read_only(db):
    with pytest.raises(Exception):
        db.execute("CREATE (:ShouldFail)")


def test_vector_index_present(db):
    meta = store.rows(db, "MATCH (m:Meta {key: 'embedding'}) RETURN m.dim AS dim")
    assert meta and meta[0]["dim"] == config.EMBED_DIM


@pytest.mark.parametrize("inquiry,verdict", [
    ("INQ-001", "PROCEED"),
    ("INQ-002", "DECLINE"),
    ("INQ-003", "DECLINE"),
    ("INQ-004", "MANUAL_REVIEW"),
    ("INQ-005", "MANUAL_REVIEW"),
])
def test_inquiry_verdicts(db, inquiry, verdict):
    assert risk.assess(db, inquiry)["verdict"] == verdict


def test_two_hop_path_is_explained(db):
    a = risk.assess(db, "INQ-005")
    network = [s for s in a["signals"] if s["signal"] == "network"][0]
    assert network["paths"][0]["hops"] == 2
    assert "Sovcomflot" in network["detail"]


def test_direct_name_match(db):
    top = risk.screen(db, "MPK Milandr Microelectronic Production Complex")[0]
    assert top["sanctioned"] and top["similarity"] >= risk.MATCH_THRESHOLD


def test_generic_words_do_not_match():
    assert risk.similarity("Steppe Components LLP", "LLC IQ Components") < 0.6
    assert risk.similarity("Microelectronic Production Complex MPK Milandr",
                           "(OOO) Microelectronic Production Complex (MPK) Milandr") == 1.0


def test_diversion_signal_armenia(db):
    d = risk.diversion_signal(db, "AM", "8542")
    assert d["flagged"] and d["ratio"] > 10


def test_showcase_queries_run(db):
    for path in sorted((config.ROOT / "queries").glob("0[1-5]*.cypher")):
        rows = store.rows(db, path.read_text(encoding="utf-8"))
        assert rows, f"{path.name} returned no rows"
