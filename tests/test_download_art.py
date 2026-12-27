from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from nonebot_plugin_hvv_acgn.catalog import download_art, import_catalog, load_catalog

_BASE = "https://binbilibili.github.io/hvv-ACGN100b/assets"
# Synthetic 1x1 black pixel, generated with Pillow; no source artwork is bundled.
_WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8L\x0e\x00\x00\x00/\x00\x00\x00\x00\x07\x10\x11\xfd\x0fDD\xff\x03"


class _Response(BytesIO):
    def __init__(self, body, status=200, length=None):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Length": str(len(body) if length is None else length)}


class _Source:
    def __init__(self):
        self.urls = []
        self.replies = {}

    def open(self, request, *, timeout):
        assert timeout == download_art._TIMEOUT
        assert request.get_header("Accept") == "image/webp"
        self.urls.append(request.full_url)
        reply = self.replies.get(request.full_url, _WEBP)
        if isinstance(reply, int):
            raise HTTPError(request.full_url, reply, "test response", {}, BytesIO())
        if callable(reply):
            reply()
            reply = _WEBP
        if isinstance(reply, tuple):
            return _Response(*reply)
        return _Response(reply)


@pytest.fixture
def source(monkeypatch):
    mirror = _Source()

    def opener(handler):
        assert isinstance(handler, download_art._NoRedirect)
        assert handler.redirect_request(None, None, 302, "", {}, "https://elsewhere.invalid/") is None
        return mirror

    monkeypatch.setattr(download_art, "build_opener", opener)
    monkeypatch.setattr(download_art, "_MIN_INTERVAL", 0)
    return mirror


def test_explicit_ids_are_deduplicated_and_can_resume(tmp_path, source, capsys):
    source.replies[f"{_BASE}/ur-bgm/273.webp"] = 404
    assert download_art.main(["--output", str(tmp_path), "--ur-bgm", "10452", "273", "10452"]) == 0
    assert source.urls == [f"{_BASE}/{name}" for name in (
        "cards/10452.webp", "ur-bgm/10452.webp", "cards/273.webp", "ur-bgm/273.webp",
    )]
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()) == [
        "cards/10452.webp", "cards/273.webp", "ur-bgm/10452.webp",
    ]
    assert "optional UR variants absent 1" in capsys.readouterr().out

    source.urls.clear()
    prior = tmp_path / "cards/10452.webp"
    prior.write_bytes(b"user-owned file")
    assert download_art.main(["10452", "--output", str(tmp_path), "273"]) == 0
    assert source.urls == []
    assert prior.read_bytes() == b"user-owned file"
    assert "already present 2" in capsys.readouterr().out


@pytest.mark.parametrize("strict", (True, False))
def test_catalog_selection_parity(tmp_path, source, card_document, strict):
    json_path = tmp_path / "cards.json"
    sqlite_path = tmp_path / "cards.sqlite3"
    json_path.write_text(json.dumps(card_document), encoding="utf-8")
    import_catalog(json_path, sqlite_path)
    pool = load_catalog(json_path, strict_tiers=strict)
    card_id = next(card.id for card in pool if card.tier == "UR")
    for path in (json_path, sqlite_path):
        source.urls.clear()
        assert download_art.main([
            "--catalog", str(path), "--tier", "UR", "--limit", "1", "--ur-bgm",
            "--output", str(tmp_path / path.suffix[1:]), *([] if strict else ["--source-tiers"]),
        ]) == 0
        assert source.urls == [f"{_BASE}/{variant}/{card_id}.webp" for variant in ("cards", "ur-bgm")]


def test_sqlite_cursor_is_closed_before_network(tmp_path, source, card_document):
    original, catalog = tmp_path / "cards.json", tmp_path / "cards.sqlite3"
    original.write_text(json.dumps(card_document), encoding="utf-8")
    import_catalog(original, catalog)
    first = card_document["cards"]["id"][0]

    def need_unlocked_database():
        with closing(sqlite3.connect(catalog, timeout=0)) as conn, conn:
            conn.execute("UPDATE cards SET name = name WHERE pos = 1")

    source.replies[f"{_BASE}/cards/{first}.webp"] = need_unlocked_database
    assert download_art.main(["--catalog", str(catalog), "--limit", "1", "--output", str(tmp_path)]) == 0


def test_sqlite_rejects_nonnumeric_id_before_network(tmp_path, source, card_document, capsys):
    original, catalog = tmp_path / "cards.json", tmp_path / "cards.sqlite3"
    original.write_text(json.dumps(card_document), encoding="utf-8")
    import_catalog(original, catalog)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        conn.execute("UPDATE cards SET id = 'not-a-number' WHERE pos = 1")
    with pytest.raises(SystemExit) as failed:
        download_art.main(["--catalog", str(catalog), "--limit", "1", "--output", str(tmp_path)])
    assert failed.value.code == 1
    assert "invalid card ID" in capsys.readouterr().err
    assert source.urls == []
    assert not (tmp_path / "cards").exists()


def test_missing_standard_reports_partial_failure_but_continues(tmp_path, source, capsys):
    source.replies[f"{_BASE}/cards/1.webp"] = 404
    assert download_art.main(["--output", str(tmp_path), "1", "2"]) == 1
    assert len(source.urls) == 2
    assert (tmp_path / "cards/2.webp").read_bytes() == _WEBP
    assert "missing 1" in capsys.readouterr().out


@pytest.mark.parametrize("reply, error", [
    (429, "HTTP Error 429"),
    (503, "HTTP Error 503"),
    (302, "HTTP Error 302"),
    (b"<html>Not an image</html>", "invalid, incomplete or oversized WebP"),
    (_WEBP[:-1], "invalid, incomplete or oversized WebP"),
    (_WEBP[:20] + b"x" + _WEBP[21:], "invalid, incomplete or oversized WebP"),
    (_WEBP + b"x" * 65, "invalid, incomplete or oversized WebP"),
    ((_WEBP, 200, len(_WEBP) + 1), "invalid, incomplete or oversized WebP"),
    ((_WEBP, 206), "unexpected HTTP 206"),
])
def test_errors_stop_without_leaving_partial_files(tmp_path, source, monkeypatch, capsys, reply, error):
    monkeypatch.setattr(download_art, "_MAX_BYTES", 64)
    source.replies[f"{_BASE}/cards/2.webp"] = reply
    with pytest.raises(SystemExit) as failed:
        download_art.main(["--output", str(tmp_path), "1", "2", "3"])
    assert failed.value.code == 1
    assert error in capsys.readouterr().err
    assert source.urls == [f"{_BASE}/cards/{card_id}.webp" for card_id in (1, 2)]
    assert [(p.name, p.read_bytes()) for p in (tmp_path / "cards").iterdir()] == [("1.webp", _WEBP)]


def test_concurrent_destination_wins_without_overwrite(tmp_path, source):
    target = tmp_path / "cards/10452.webp"
    source.replies[f"{_BASE}/cards/10452.webp"] = lambda: target.write_bytes(b"saved elsewhere")
    assert download_art.main(["--output", str(tmp_path), "10452"]) == 0
    assert list(target.parent.iterdir()) == [target]
    assert target.read_bytes() == b"saved elsewhere"


def test_requests_are_paced(tmp_path, source, monkeypatch):
    current, pauses = 42.0, []

    def sleep(seconds):
        nonlocal current
        pauses.append(seconds)
        current += seconds

    monkeypatch.setattr(download_art, "time", SimpleNamespace(monotonic=lambda: current, sleep=sleep))
    monkeypatch.setattr(download_art, "_MIN_INTERVAL", 1.0)
    assert download_art.main(["--output", str(tmp_path), "1", "2", "3"]) == 0
    assert pauses == [1.0, 1.0]


@pytest.mark.parametrize("args", [[], ["0"], ["../10452"], ["9223372036854775808"],
                                  ["--catalog", "cards.json", "10452"], ["--limit", "1", "10452"]])
def test_invalid_selection_never_requests_download(source, args):
    with pytest.raises(SystemExit) as failed:
        download_art.main(args)
    assert failed.value.code == 2
    assert source.urls == []
