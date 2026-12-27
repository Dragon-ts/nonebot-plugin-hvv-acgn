import sys

import pytest

from nonebot_plugin_hvv_acgn.catalog import prepare_ur


def test_existing_template_directory_is_never_replaced(tmp_path, monkeypatch, capsys):
    output = tmp_path / "ur-template"
    output.mkdir()
    file = output / "keep.txt"
    file.write_bytes(b"existing")
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with pytest.raises(SystemExit) as result:
        prepare_ur.main(["--output", str(output)])
    assert result.value.code == 1
    assert "output already exists" in capsys.readouterr().err
    assert file.read_bytes() == b"existing"


def test_invalid_viewer_url_fails_before_creating_template(tmp_path, capsys):
    output = tmp_path / "nested" / "new"
    with pytest.raises(SystemExit) as result:
        prepare_ur.main(["--output", str(output), "--site", "file:///local/viewer"])
    assert result.value.code == 1
    assert "HTTP(S) viewer URL" in capsys.readouterr().err
    assert not output.parent.exists()
