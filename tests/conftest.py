import json
import os
from pathlib import Path

import nonebot
import pytest


def pytest_configure() -> None:
    nonebot.init(driver="~none", command_start={"/"}, log_level="WARNING")
    assert nonebot.load_plugin("nonebot_plugin_hvv_acgn") is not None


@pytest.fixture
def card_document():
    return {
        "pool": "fixture",
        "tiers": ["N", "R", "SR", "SSR", "UR"],
        "works": [[10, "电子音乐", 3, 2007], [20, "测试动画", 2, 2026]],
        "cards": {
            "id": list(range(101, 108)),
            "tier": [0, 4, 3, 2, 1, 0, 0],
            "name": ["初音未来", "镜音铃", "角色三", "角色四", "角色五", "普通一", "普通二"],
            "ja": ["初音ミク", "鏡音リン", "", "", "", "", ""],
            "work": [0, 0, 1, 1, 1, 1, 1],
        },
    }


@pytest.fixture
def cards_path(tmp_path, card_document):
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(card_document, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def local_font():
    font = pytest.importorskip("PIL.ImageFont")
    for name in ("msyh.ttc", "NotoSansCJK-Regular.ttc", "PingFang.ttc", "DejaVuSans.ttf", "segoeui.ttf"):
        try:
            path = Path(os.fsdecode(font.truetype(name, 16).path))
        except OSError:
            continue
        if path.is_file():
            return path.resolve()
    pytest.skip("rendering tests require an installed font")
