import json
import sqlite3
from pathlib import PureWindowsPath
from random import Random

import pytest

from nonebot_plugin_hvv_acgn.catalog import CardPool, PoolFormatError, SQLiteCardPool, import_catalog, load_catalog
from nonebot_plugin_hvv_acgn.catalog.profile import CardProfile, ProfileFormatError, RadarValue, Talent
from nonebot_plugin_hvv_acgn.catalog.sqlite_catalog import _read_only_uri


def test_read_only_uri_encodes_unc_as_a_path():
    path = PureWindowsPath("//server/share/cards #1.sqlite3")
    assert _read_only_uri(path) == "file:////server/share/cards%20%231.sqlite3?mode=ro"


def _write_fixture(path, document, *, encoding="utf-8"):
    path.write_text(json.dumps(document), encoding=encoding)


@pytest.mark.parametrize("strict", (True, False))
def test_sqlite_strict_and_source_draws_match_json(card_document, tmp_path, strict):
    # ID order is deliberately not the popularity order.
    card_document["cards"]["id"].reverse()
    source, target = tmp_path / "cards.json", tmp_path / "catalog #1.sqlite3"
    _write_fixture(source, card_document)
    assert import_catalog(source, target) == 7
    memory = CardPool.load(source, strict_tiers=strict)
    sqlite = load_catalog(target, strict_tiers=strict)
    assert isinstance(sqlite, SQLiteCardPool)
    assert len(sqlite) == len(memory)
    assert list(sqlite) == list(memory)
    assert [sqlite.get(card.id) for card in memory] == list(memory)
    assert sqlite.get(999) is None
    assert sqlite.draw_basic(True, rng=Random(8)) == memory.draw_basic(True, rng=Random(8))
    memory_rng, sqlite_rng = Random(42), Random(42)
    assert [sqlite.draw_basic(rng=sqlite_rng) for _ in range(100)] == [
        memory.draw_basic(rng=memory_rng) for _ in range(100)
    ]


def test_sqlite_normalized_search_matches_json_order(card_document, tmp_path):
    card_document["works"][0][1] = "86 · Straße · 作品"
    card_document["cards"]["name"][2] = "Straße"
    card_document["cards"]["name"][3] = "%_ test"
    card_document["cards"]["id"][5] = 2**63 - 1
    source, target = tmp_path / "cards.json", tmp_path / "cards.sqlite3"
    _write_fixture(source, card_document)
    import_catalog(source, target)
    memory, sqlite = CardPool.load(source), SQLiteCardPool(target)
    assert [card.id for card in sqlite.find("ＳＴＲＡＳＳＥ")] == [103, 101, 102]
    for query, limit in [
        ("ＳＴＲＡＳＳＥ", 1), ("Straße", 5), ("86", 5), ("%_", 5),
        ("初音ミク", 5), ("作品", 5), ("＃１０７", 5), ("#9223372036854775807", 5),
        ("#9223372036854775808", 5), ("#0", 5), ("", 5), ("测试动画", 0),
    ]:
        assert sqlite.find(query, limit) == memory.find(query, limit)


def test_import_reuses_validation_and_never_overwrites(card_document, tmp_path):
    card_document["cards"]["name"][0] = "初音\n  [CQ:literal]"
    source, target = tmp_path / "cards.json", tmp_path / "cards.sqlite3"
    _write_fixture(source, card_document, encoding="utf-8-sig")
    import_catalog(source, target)
    original = target.read_bytes()
    assert SQLiteCardPool(target).get(101).name == "初音 ［CQ:literal]"
    assert target.read_bytes() == original
    with pytest.raises(FileExistsError):
        import_catalog(source, target)
    assert target.read_bytes() == original

    card_document["cards"]["id"][0] = True
    _write_fixture(source, card_document)
    invalid_target = tmp_path / "invalid.sqlite3"
    with pytest.raises(PoolFormatError, match="invalid or duplicate card ID"):
        import_catalog(source, invalid_target)
    assert not invalid_target.exists()


def test_catalog_rejects_missing_and_unrelated_database(tmp_path):
    path = tmp_path / "game.sqlite3"
    with pytest.raises(FileNotFoundError):
        load_catalog(path)
    assert not path.exists()
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE players (user_id TEXT PRIMARY KEY)")
        conn.commit()
    finally:
        conn.close()
    with pytest.raises(PoolFormatError, match="not a supported SQLite card catalog"):
        load_catalog(path)


@pytest.mark.parametrize("strict", (True, False))
def test_card_face_data_survives_offline_import(card_document, tmp_path, strict):
    card_document["media"] = {"3": "音乐", "2": "动画"}
    card_document["cards"]["gender"] = ["F", "", "M", "", "", "", ""]
    # Work titles are not unique identifiers: keep ranks and years per original entry.
    card_document["works"][1][1] = card_document["works"][0][1]
    source, records, target = (tmp_path / name for name in ("cards.json", "sr.json", "catalog.db"))
    _write_fixture(source, card_document)
    _write_fixture(records, {
        "attributes": ["战力", "智力", "魅力", "羁绊", "幸运"],
        "talents": ["测试一", "测试二"],
        "cards": {"101": [[20, 70, 120, 92, 40], [1, 0], "测试愿望"]},
    })
    import_catalog(source, target, records_path=records)
    memory = load_catalog(source, strict_tiers=strict, with_profiles=True, records_path=records)
    source.unlink()
    records.unlink()
    catalog = load_catalog(target, strict_tiers=strict)
    for card in memory:
        assert catalog.profile_for(catalog.get(card.id)) == memory.profile_for(card)
    profile = catalog.profile_for(catalog.get(101))
    assert (profile.rank, profile.work_rank, profile.work_count, profile.year, profile.media, profile.gender) == (
        1, 1, 2, 2007, "音乐", "女",
    )
    assert profile.radar == (RadarValue(20), RadarValue(70), RadarValue(92), RadarValue(100, "R"),
                             RadarValue(40), RadarValue(120, "SR"))
    assert profile.wish == "测试愿望"
    expected_talents = (Talent("测试二", "UR"), Talent("测试一", "SSR")) if strict else (
        Talent("测试二", "R"), Talent("测试一", "R"),
    )
    assert profile.talents == expected_talents
    assert (catalog.profile_for(catalog.get(103)).year, catalog.profile_for(catalog.get(103)).work_count) == (2026, 5)


@pytest.mark.parametrize("strict", (True, False))
def test_new_catalog_provides_regular_stats_in_all_tiers_without_sr(cards_path, tmp_path, strict):
    target = tmp_path / "regular.sqlite3"
    import_catalog(cards_path, target)
    sqlite_pool = load_catalog(target, strict_tiers=strict)
    json_pool = load_catalog(cards_path, strict_tiers=strict, with_profiles=True)
    for card in json_pool:
        profile = json_pool.profile_for(card)
        assert profile.score is not None and len(profile.radar) == 6
        assert profile.rank is not None and profile.work_rank is not None
        assert not profile.wish and not profile.talents
        assert sqlite_pool.profile_for(sqlite_pool.get(card.id)) == profile


def test_legacy_sqlite_catalog_can_still_supply_basic_face(cards_path, tmp_path):
    current = tmp_path / "current.db"
    legacy = tmp_path / "legacy.db"
    import_catalog(cards_path, current)
    conn = sqlite3.connect(legacy)
    try:
        conn.execute("ATTACH DATABASE ? AS current", (str(current),))
        conn.executescript("""
            CREATE TABLE works AS SELECT id, title, folded_title FROM current.works;
            CREATE TABLE cards AS SELECT pos, id, tier, name, ja, work_id, folded_name, folded_ja FROM current.cards;
            PRAGMA application_id = 0x48565641;
            PRAGMA user_version = 1;
        """)
    finally:
        conn.close()
    catalog = load_catalog(legacy)
    card = catalog.get(101)
    assert card.tier == "UR"
    assert catalog.profile_for(card) == CardProfile(rank=1)


@pytest.mark.parametrize("payload", ("{}", "[" * 2048 + "]" * 2048))
def test_invalid_optional_records_do_not_create_output(cards_path, tmp_path, payload):
    records = tmp_path / "sr.json"
    records.write_text(payload, encoding="utf-8")
    out = tmp_path / "target.db"
    with pytest.raises(ProfileFormatError):
        import_catalog(cards_path, out, records_path=records)
    assert not out.exists()
