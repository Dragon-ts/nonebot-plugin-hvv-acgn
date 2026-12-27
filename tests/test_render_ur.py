import json
from dataclasses import replace
from io import BytesIO
from struct import pack
from zlib import crc32

import pytest

from nonebot_plugin_hvv_acgn.catalog import Card
from nonebot_plugin_hvv_acgn.catalog.profile import CardProfile, RadarValue, Talent
from nonebot_plugin_hvv_acgn.catalog.ur_layout import SIZE, parse_layout
from nonebot_plugin_hvv_acgn import images


def test_original_ur_cache_uses_template_and_keeps_png_lossless(tmp_path, ur_template_dir, local_font, monkeypatch):
    pillow = pytest.importorskip("PIL.Image")
    pytest.importorskip("fontTools")
    assets = tmp_path / "assets"
    assets.mkdir()
    pillow.new("RGB", (90, 120), "hotpink").save(assets / "102.webp")
    cache = tmp_path / "cache"
    monkeypatch.setattr(images, "_MAX_CACHE_FILES", 2)
    card = Card(102, "测试角色", "テスト", "测试作品", "UR")
    profile = CardProfile(1, 1, 2, 2026, "游戏", "女", 98, "愿望",
                          (RadarValue(82),) * 6, (Talent("天赋", "UR"),))
    lookup = lambda card: profile
    service = images.create_image_service(assets, local_font, cache, ur_template_dir=ur_template_dir)
    assert service is not None
    first = service.render(card, lookup)
    with pillow.open(BytesIO(first)) as result:
        assert result.format == "PNG" and result.size == SIZE
        result.load()
    saved, = cache.glob("card-*.png")
    assert first == saved.read_bytes()
    with monkeypatch.context() as patch:
        def no_rerender(*args):
            pytest.fail("PNG cache hit unexpectedly invoked Pillow rasterization")
        patch.setattr(service._ur_template, "render", no_rerender)
        assert service.render(card, lookup) == first
    with BytesIO() as wrong_size:
        pillow.new("RGB", (90, 120), "yellow").save(wrong_size, format="PNG")
        saved.write_bytes(wrong_size.getvalue())
    assert service.render(card, lookup) == first == saved.read_bytes()

    corrupt = bytearray(first)
    idat = corrupt.index(b"IDAT", 33)
    chunk_length = int.from_bytes(corrupt[idat - 4:idat], "big")
    corrupt[idat + 4 + chunk_length] ^= 1  # Invalid IDAT checksum, otherwise decodable.
    saved.write_bytes(corrupt)
    assert service.render(card, lookup) == first == saved.read_bytes()

    # Re-loading edited blank layers must not pick up a stale cache entry.
    pillow.new("RGBA", SIZE, (0, 0, 0, 50)).save(ur_template_dir / "ur-foil.png")
    service = images.create_image_service(assets, local_font, cache, ur_template_dir=ur_template_dir)
    assert service.render(card, lookup) != first
    assert len(list(cache.glob("card-*.png"))) == 2
    with pillow.open(BytesIO(service.render(replace(card, tier="SSR"), lookup))) as result:
        assert result.format == "JPEG"
    assert len(list(cache.glob("card-*"))) == 2


@pytest.mark.parametrize("bad_template", ("missing", "oversized"))
def test_explicitly_invalid_ur_template_does_not_replace_requested_style(
    tmp_path, local_font, ur_template_dir, bad_template,
):
    pillow = pytest.importorskip("PIL.Image")
    pytest.importorskip("fontTools")
    pillow.new("RGB", (50, 70), "hotpink").save(tmp_path / "102.webp")
    if bad_template == "oversized":
        layer = ur_template_dir / "ur-base.png"
        content = bytearray(layer.read_bytes())
        content[16:24] = pack(">II", 20000, 20000)  # A valid header, not a large allocation.
        content[29:33] = pack(">I", crc32(content[12:29]))
        layer.write_bytes(content)
    else:
        ur_template_dir = tmp_path / "missing"
    service = images.create_image_service(tmp_path, local_font, None, ur_template_dir=ur_template_dir)
    assert service is not None
    card = Card(102, "角色", "", "作品", "UR")
    assert service.render(card, lambda _: CardProfile()) is None
    assert service.render(replace(card, tier="SSR"), lambda _: CardProfile()).startswith(b"\xff\xd8")


@pytest.mark.parametrize("key,value", [
    ("artBox", [60, 30, float("nan"), 560]),
    ("referenceTiers", ["bad"] * 6),
    ("text", {"name": []}),
])
def test_validation_rejects_incompatible_geometry(ur_template_dir, key, value):
    doc = json.loads((ur_template_dir / "ur-layout.json").read_bytes())
    doc[key] = value
    with pytest.raises(ValueError, match="invalid ur-layout.json"):
        parse_layout(json.dumps(doc).encode())


def test_ur_text_comes_from_catalog_not_reference_card():
    pytest.importorskip("PIL.Image")
    pytest.importorskip("fontTools")
    from nonebot_plugin_hvv_acgn.render_ur import _model

    card = Card(42, "角色", "別名", "一" * 22, "UR")
    profile = CardProfile(rank=1111, work_rank=2, work_count=10, year=2001, media="游戏", gender="女", score=99,
                          wish="愿望内容", talents=(Talent("测试天赋", "UR"),))
    text = _model(card, profile)
    assert text["serial"] == [["NO. 000042"]]
    assert text["origin"] == [["別名 · " + "一" * 19 + "…", "2001年 · 游戏 · 女"]]
    assert text["rankValues"] == [["第", "1,111", "名"], ["2", " / 10"], ["2001", "年"]]
    assert text["wish"] == [["「愿望内容」"]] and text["tagNames"] == [["测试天赋"]]


def test_unused_tags_remove_only_empty_baked_chip_backgrounds():
    pillow = pytest.importorskip("PIL.Image")
    draw = pytest.importorskip("PIL.ImageDraw")
    pytest.importorskip("fontTools")
    from nonebot_plugin_hvv_acgn.render_ur import _clear_unused_tags

    base = pillow.new("RGBA", SIZE, "white")
    ink = draw.Draw(base)
    boxes = ((44, 1229, 268, 1269), (276, 1229, 500, 1269), (44, 1281, 268, 1321))
    for box in boxes:
        ink.rounded_rectangle(box, 8, fill="pink")
    layout = {"wishBox": [44, 810, 456, 64], "text": {
        "tagNames": [[{"baseline": y, "size": 24}] for y in (1257, 1257, 1309)],
        "tagGrades": [[{"x": x}] for x in (90, 319, 86)],
    }}
    for kept in range(4):
        picture = base.copy()
        _clear_unused_tags(picture, layout, kept)
        for i, (x, y, _, _) in enumerate(boxes):
            expected = base.getpixel((x + 16, y + 10)) if i < kept else (255, 255, 255, 255)
            assert picture.getpixel((x + 16, y + 10)) == expected
    assert base.getpixel((60, 1291)) != (255, 255, 255, 255)


def test_ur_template_shows_summary_and_no_talent(tmp_path, local_font, ur_template_dir, monkeypatch):
    pillow = pytest.importorskip("PIL.Image")
    pytest.importorskip("fontTools")
    from nonebot_plugin_hvv_acgn import render_ur as renderer

    model = renderer._model(Card(42, "角色", "", "作品", "UR"), CardProfile())
    assert model["wishTitle"] == [["简介"]] and model["wish"] == [["暂无资料"]]
    assert model["score"] == [["—"]]
    art = tmp_path / "42.webp"
    pillow.new("RGB", (40, 60), "pink").save(art)
    template = renderer.URTemplate(ur_template_dir, (local_font, local_font), custom_font=True)
    words = []
    put = template.text.put

    def record(draw, value, spec, **kwargs):
        words.append(value)
        return put(draw, value, spec, **kwargs)

    monkeypatch.setattr(template.text, "put", record)
    profile = CardProfile(summary="这是本地简介。")
    data = template.render(Card(42, "角色", "", "作品", "UR"), profile, art)
    assert {"简介", "这是本地简介。", "天赋", "无", "—"} <= set(words)
    with pillow.open(BytesIO(data)) as picture:
        assert picture.size == SIZE
        picture.verify()
