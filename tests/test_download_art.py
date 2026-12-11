from __future__ import annotations

import json
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from hvv_acgn_catalog import download_art, import_catalog, load_catalog

_BASE = "https://binbilibili.github.io/hvv-ACGN100b/assets"
# A synthetic container to test framing, not a bundled illustration.
_WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8L\x04\x00\x00\x00test"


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
        return BytesIO(reply)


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
    assert download_art.main(["--output", str(tmp_path), "10452", "273"]) == 0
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
    (_WEBP + b"x" * 65, "invalid, incomplete or oversized WebP"),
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
