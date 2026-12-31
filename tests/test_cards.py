import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cards
from cards import (
    Card,
    DrawError,
    build_registry,
    draw_random,
    natural_key,
    parse_card_spec,
    parse_exclusions,
    parse_range_spec,
    scan_pool,
    strip_sort_prefix,
)


def make_pool(tmp_path: Path, files: list[str]) -> Path:
    folder = tmp_path / "pool"
    folder.mkdir()
    for name in files:
        (folder / name).write_bytes(b"x")
    return folder


def test_strip_sort_prefix_only_digits_underscore():
    assert strip_sort_prefix("01_黑桃A") == "黑桃A"
    assert strip_sort_prefix("43_方片4") == "方片4"
    assert strip_sort_prefix("007_愚者") == "愚者"
    assert strip_sort_prefix("01-愚者") == "01-愚者"
    assert strip_sort_prefix("01 愚者") == "01 愚者"
    assert strip_sort_prefix("愚者") == "愚者"
    assert strip_sort_prefix("007") == "007"
    assert strip_sort_prefix("1_2_3") == "2_3"


def test_natural_key_orders_numbers_numerically():
    names = ["10_黑桃10.webp", "2_黑桃2.webp", "1_黑桃A.webp", "01_黑桃A.webp"]
    ordered = sorted(names, key=lambda n: (natural_key(n), n.casefold()))
    assert ordered[0] in ("01_黑桃A.webp", "1_黑桃A.webp")
    assert ordered[-1] == "10_黑桃10.webp"


def test_scan_pool_rules(tmp_path):
    folder = make_pool(
        tmp_path,
        [
            "01_黑桃A.webp",
            "02_黑桃2.png",
            "02_黑桃2.jpg",  # duplicate card name, ignored
            ".hidden.webp",
            "notes.txt",
            "01-不剥.webp",
            "10_黑桃10.webp",
        ],
    )
    warnings = []
    pool = scan_pool("test", folder, warn=warnings.append)
    assert pool is not None
    assert [c.name for c in pool.cards] == ["01-不剥", "黑桃A", "黑桃2", "黑桃10"]
    assert next(c for c in pool.cards if c.name == "黑桃A").stem == "01_黑桃A"
    assert any("卡名相同" in w for w in warnings)


def test_build_registry_enabled_modes(tmp_path):
    presets = tmp_path / "presets"
    for name in ("poker", "tarot"):
        d = presets / name
        d.mkdir(parents=True)
        (d / "01_A.webp").write_bytes(b"x")
    custom = tmp_path / "pools"
    for name in ("anime", "zebra"):
        d = custom / name
        d.mkdir(parents=True)
        (d / "01_B.webp").write_bytes(b"x")

    reg = build_registry(presets, custom, ["poker"], [])
    assert list(reg.pools) == ["poker", "tarot", "anime", "zebra"]
    assert reg.default_pool == "poker"

    reg = build_registry(presets, custom, ["poker", "tarot"], [])
    assert list(reg.pools) == ["poker", "tarot"]
    assert reg.default_pool == "poker"

    reg = build_registry(presets, custom, ["poker"], ["anime"])
    assert "anime" not in reg.pools
    assert reg.default_pool == "poker"

    reg = build_registry(presets, custom, [], [])
    assert list(reg.pools) == ["poker", "tarot", "anime", "zebra"]
    assert reg.default_pool is None

    reg = build_registry(presets, custom, ["poker"], ["poker"])
    assert "poker" not in reg.pools
    assert reg.default_pool is None


def test_parse_exclusions_exact_and_global(tmp_path):
    folder = make_pool(tmp_path, ["43_方片4.webp", "01_愚者.webp", "02_愚者2.webp"])
    pool = scan_pool("poker", folder)
    assert pool is not None
    reg = cards.PoolRegistry(
        pools={"poker": pool}, default_pool="poker", all_names=["poker"]
    )
    assert parse_exclusions(["poker/方片4"], reg) == {("poker", "方片4")}
    assert parse_exclusions(["方片4"], reg) == {("poker", "方片4")}
    assert parse_exclusions(["poker/方片4.webp"], reg) == {("poker", "方片4")}
    assert parse_exclusions(["poker/43_方片4"], reg) == {("poker", "方片4")}
    warnings = []
    assert parse_exclusions(["poker/方块4"], reg, warn=warnings.append) == set()
    assert warnings


def test_extension_like_card_name_matches(tmp_path):
    folder = make_pool(tmp_path, ["01_cat.jpg.webp", "02_dog.png"])
    pool = scan_pool("pool", folder)
    assert pool is not None
    assert [c.name for c in pool.cards] == ["cat.jpg", "dog"]
    assert [c.name for c in parse_card_spec("cat.jpg", pool)] == ["cat.jpg"]
    assert parse_exclusions(
        ["cat.jpg"],
        cards.PoolRegistry(
            pools={"pool": pool}, default_pool="pool", all_names=["pool"]
        ),
    ) == {("pool", "cat.jpg")}


def test_parse_card_spec_index_range_name(tmp_path):
    folder = make_pool(
        tmp_path, ["01_黑桃A.webp", "02_黑桃2.webp", "03_黑桃3.webp", "04_黑桃4.webp"]
    )
    pool = scan_pool("poker", folder)
    assert pool is not None
    assert [c.name for c in parse_card_spec("1-3,黑桃4", pool)] == [
        "黑桃A",
        "黑桃2",
        "黑桃3",
        "黑桃4",
    ]
    assert [c.name for c in parse_card_spec("2,1", pool)] == ["黑桃2", "黑桃A"]
    assert [c.name for c in parse_card_spec("黑桃2.webp", pool)] == ["黑桃2"]
    assert [c.name for c in parse_card_spec("1,1-2", pool)] == ["黑桃A", "黑桃2"]
    with pytest.raises(DrawError):
        parse_card_spec("5", pool)
    with pytest.raises(DrawError):
        parse_card_spec("不存在", pool)


def test_parse_range_spec():
    assert parse_range_spec("all", 4) == [1, 2, 3, 4]
    assert parse_range_spec("全部", 4) == [1, 2, 3, 4]
    assert parse_range_spec("所有", 4) == [1, 2, 3, 4]
    assert parse_range_spec("1-2,4", 4) == [1, 2, 4]
    assert parse_range_spec("2,2,1", 4) == [2, 1]
    with pytest.raises(DrawError):
        parse_range_spec("3-1", 4)
    with pytest.raises(DrawError):
        parse_range_spec("0-2", 4)
    with pytest.raises(DrawError):
        parse_range_spec("abc", 4)


def test_draw_random_no_replacement():
    cards_list = [
        Card("p", f"c{i}", f"0{i}_c{i}", Path(f"/tmp/c{i}.webp")) for i in range(5)
    ]
    drawn = draw_random(cards_list, 3)
    assert len({c.name for c in drawn}) == 3
    with pytest.raises(DrawError):
        draw_random(cards_list, 6)


def test_manifest_schema_consistency():
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
    assert manifest["plugin_id"] == "kira_card_draw"
    assert manifest["author"] == "沈闵时/minis shen+znq19"
    assert manifest["repo"] == "https://github.com/znq19/Kira-card-draw"
    assert set(schema) == {"enabled_pools", "blacklist_pools", "excluded_cards"}
    assert "include_jokers" not in schema
    assert "deck_preset" not in schema
    assert schema["enabled_pools"]["default"] == ["poker"]
    assert schema["blacklist_pools"]["default"] == []
    assert schema["excluded_cards"]["default"] == ["poker/方片4"]
    for field in schema.values():
        assert field["type"] == "list"
        assert field["name"] and field["hint"] and "default" in field
        assert "zh" in field["locales"]
