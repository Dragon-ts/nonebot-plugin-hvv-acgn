import json
import os

import pytest

from nonebot_plugin_hvv_acgn.catalog import summaries
from nonebot_plugin_hvv_acgn.catalog.summaries import LocalSummaries


def _write_json(path, document):
    path.write_text(json.dumps(document), encoding="utf-8")


def test_same_shard_lookup(tmp_path):
    _write_json(tmp_path / "0f.json", {"15": "First", "271": "Second", "527": None, "16": "Wrong shard"})
    local = LocalSummaries(tmp_path)
    assert local.get(15) == "First"
    assert local.get(271) == "Second"
    assert local.get(527) == ""
    assert local.get(783) == ""
    assert local.get(16) == ""


class _IntSubclass(int):
    pass


@pytest.mark.parametrize("card_id", [True, False, 1.0, "1", None, 0, -1, _IntSubclass(1)])
def test_requires_exact_positive_int(tmp_path, card_id):
    _write_json(tmp_path / "01.json", {"1": "Found"})
    assert LocalSummaries(tmp_path).get(card_id) == ""


@pytest.mark.parametrize("data", [
    b'{"1":', b'["not an object"]', b'{"1":"\xff"}',
    b'{"1":' + b"[" * 2048 + b"]" * 2048 + b"}",
])
def test_unusable_shard(tmp_path, data):
    (tmp_path / "01.json").write_bytes(data)
    assert LocalSummaries(tmp_path).get(1) == ""


def test_oversized_and_nonregular_shards(tmp_path):
    (tmp_path / "01.json").write_bytes(b'{"1":"Found"}' + b" " * (4 * 1024 * 1024))
    (tmp_path / "02.json").mkdir()
    local = LocalSummaries(tmp_path)
    assert local.get(1) == ""
    assert local.get(2) == ""


def test_normalization_and_length(tmp_path):
    _write_json(tmp_path / "01.json", {
        "1": " \t合成\u3000简介\r\n \ud800😀\udfff   文本 ",
        "257": "\t" * 1700 + "界" * 1700,
        "513": "\u3000\r\n\ud800",
    })
    local = LocalSummaries(tmp_path)
    assert local.get(1) == "合成 简介 😀 文本"
    assert local.get(257) == "界" * 1600
    assert local.get(513) == ""


def test_only_looks_in_configured_directory(tmp_path):
    _write_json(tmp_path / "01.json", {"1": "Outside"})
    directory = tmp_path / "summary"
    local = LocalSummaries(directory)
    assert local.get(1) == ""
    directory.mkdir()
    _write_json(directory / "1.json", {"1": "Incorrect filename"})
    assert local.get(1) == ""
    _write_json(directory / "01.json", {"1": "Inside"})
    assert local.get(1) == "Inside"
    assert LocalSummaries(tmp_path).get(1) == "Outside"


def test_does_not_follow_shard_symlink(tmp_path):
    outside = tmp_path / "outside.json"
    _write_json(outside, {"1": "Outside"})
    directory = tmp_path / "summary"
    directory.mkdir()
    try:
        (directory / "01.json").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is unavailable")
    assert LocalSummaries(directory).get(1) == ""


def test_refreshes_changed_or_removed_shard(tmp_path):
    path = tmp_path / "01.json"
    _write_json(path, {"1": "Before"})
    local = LocalSummaries(tmp_path)
    assert local.get(1) == "Before"
    previous = path.stat()
    _write_json(path, {"1": "After!"})
    os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns + 2_000_000_000))
    assert local.get(1) == "After!"
    path.unlink()
    assert local.get(1) == ""


def test_cache_evicts_least_recently_used_shard(tmp_path, monkeypatch):
    for card_id in range(1, 10):
        _write_json(tmp_path / f"{card_id:02x}.json", {str(card_id): str(card_id)})
    reads = []
    read_rows = summaries._read_rows

    def record_read(path):
        reads.append(path.name)
        return read_rows(path)

    monkeypatch.setattr(summaries, "_read_rows", record_read)
    local = LocalSummaries(tmp_path)
    for card_id in (*range(1, 9), 1, 9, 1, 2):
        assert local.get(card_id) == str(card_id)
    assert reads == [*(f"{n:02x}.json" for n in range(1, 10)), "02.json"]
