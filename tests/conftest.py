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


@pytest.fixture
def ur_template_dir(tmp_path):
    image = pytest.importorskip("PIL.Image")
    from nonebot_plugin_hvv_acgn.catalog.ur_layout import LAYERS, RUNS, SIZE

    folder = tmp_path / "ur-template"
    folder.mkdir()
    # Generated test art/layout, not a screenshot or data from the upstream game.
    for name, color in zip(LAYERS, ("#e3d4f3", "#00000000", "#00000000", "#d5246b")):
        image.new("RGBA", SIZE, color).save(folder / name)
    doc = {
        "format": 1,
        "artBox": [60, 22, 424, 566], "artRadius": 13,
        "originBox": [40, 667, 464, 50], "wishBox": [40, 805, 464, 60],
        "svg": [40, 880, 464, 300], "radarLabels": [[40, 870, 80, 50]] * 6,
        "referenceTiers": ["N", "N", "N", "R", "N", "N"], "badge": None,
        "shape": {key: [115, 50, 121, 165] for key in ("fill", "stroke", "grid", "dot", "fillN", "fillR")},
        "text": {},
    }
    for index, (key, lengths) in enumerate(RUNS.items()):
        doc["text"][key] = [[{
            "x": 453 if key == "score" else 43 + 50 * j,
            "baseline": 600 + index * 36 + 24 * (i + j), "w": 35, "boxWidth": 180,
            "size": 19, "weight": 400, "spacing": 0, "color": [37, 24, 50, 255],
        } for j in range(length)] for i, length in enumerate(lengths)]
    (folder / "ur-layout.json").write_text(json.dumps(doc), encoding="utf-8")
    return folder
