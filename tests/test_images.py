import io
from concurrent.futures import ThreadPoolExecutor

import pytest

from hvv_acgn_catalog import Card
from hvv_acgn_catalog.profile import TIERS, CardProfile, RadarValue, Talent
from nonebot_plugin_hvv_acgn import images


@pytest.fixture
def catalog_card():
    return Card(123, "用于测试的特别长的卡片标题——不截断其他字段", "テスト", "测试作品", "UR")


def test_cache_prefers_local_ur_variant_and_invalidates_assets(tmp_path, catalog_card, monkeypatch):
    pillow = pytest.importorskip("PIL.Image")
    preferred = tmp_path / "ur-bgm" / "123.webp"
    default = tmp_path / "cards" / "123.webp"
    for path in (preferred, default):
        path.parent.mkdir()
        path.write_bytes(b"first")
    font = tmp_path / "font.ttc"
    font.touch()
    cache = tmp_path / "cache"
    cache.mkdir()
    unowned = cache / "other.jpg"
    unowned.touch()
    monkeypatch.setattr(images, "_MAX_CACHE_FILES", 2)
    calls = []

    def raster(card, profile, path, fonts):
        calls.append(path)
        color = "#dd8855" if path.read_bytes() == b"first" else "#6688ee"
        with io.BytesIO() as output:
            pillow.new("RGB", (32, 48), color).save(output, format="JPEG")
            return output.getvalue()

    service = images.CardImages(tmp_path, (font, font), cache, raster)
    profile = CardProfile(rank=5)
    lookup = lambda card: profile
    with ThreadPoolExecutor(4) as pool:
        result = list(pool.map(lambda _: service.render(catalog_card, lookup), range(8)))
    assert len(set(result)) == 1
    assert calls == [preferred]
    cached = list(cache.glob("card-*.jpg"))
    assert len(cached) == 1
    # Correct boundary markers are not enough: corrupted JPEGs must be regenerated.
    cached[0].write_bytes(b"\xff\xd8bad\xff\xd9")
    assert service.render(catalog_card, lookup) == result[0]
    assert calls == [preferred, preferred]

    preferred.write_bytes(b"replaced artwork")
    assert service.render(catalog_card, lookup) != result[0]
    profile = CardProfile(rank=10)
    service.render(catalog_card, lookup)
    assert len(list(cache.glob("card-*.jpg"))) == 2
    assert unowned.exists()
    assert not list(cache.glob(".render-*"))
    preferred.unlink()
    assert service.render(catalog_card, lookup) is not None
    assert calls == [preferred, preferred, preferred, preferred, default]


def test_image_cache_is_optional_and_bad_ur_art_can_fall_back(tmp_path, catalog_card):
    preferred = tmp_path / "ur-bgm" / "123.webp"
    preferred.parent.mkdir()
    preferred.touch()
    fallback = tmp_path / "123.webp"
    fallback.touch()
    unwriteable = tmp_path / "a-file-not-a-directory"
    unwriteable.touch()
    calls = []

    def raster(card, profile, path, fonts):
        calls.append(path)
        if path == preferred:
            raise OSError("corrupted local WebP")
        return b"\xff\xd8generated\xff\xd9"

    service = images.CardImages(tmp_path, (unwriteable, unwriteable), unwriteable, raster)
    assert service.render(catalog_card, lambda card: CardProfile()) == b"\xff\xd8generated\xff\xd9"
    assert calls == [preferred, fallback]
    preferred.unlink()
    fallback.unlink()

    def should_not_lookup(card):
        pytest.fail("no artwork: should not look up the visual profile")

    assert service.render(catalog_card, should_not_lookup) is None


def test_font_path_resolution_failure_does_not_enable_images(tmp_path, monkeypatch):
    pytest.importorskip("PIL.Image")
    from nonebot_plugin_hvv_acgn import render_card

    def unresolved(path):
        raise RuntimeError("Could not determine home directory")

    monkeypatch.setattr(render_card, "resolve_fonts", unresolved)
    assert images.create_image_service(tmp_path, tmp_path / "font.ttf", None) is None


@pytest.mark.parametrize("tier", TIERS)
def test_pillow_render_has_a_publishable_card_face(tier, tmp_path, local_font, catalog_card):
    pillow = pytest.importorskip("PIL.Image")
    from nonebot_plugin_hvv_acgn.render_card import render_card, resolve_fonts

    img = tmp_path / "portrait.webp"
    pillow.new("RGB", (84, 120), "#674cdd").save(img)
    profile = CardProfile(rank=5, work_rank=1, work_count=2, year=2007, media="动画", gender="女", score=98,
                          wish="测试一条显示在卡片上的愿望", radar=tuple(RadarValue(v) for v in (5, 42, 68, 100, 71, 90)),
                          talents=tuple(Talent(f"测试标签{i}", tier) for i in range(3)))
    card = Card(catalog_card.id, catalog_card.name, catalog_card.ja, catalog_card.work, tier)
    data = render_card(card, profile, img, resolve_fonts(local_font))
    with pillow.open(io.BytesIO(data)) as result:
        assert result.width >= 480 and result.height > result.width
        assert result.format == "JPEG"
        if tier == "UR":
            assert result.size == (544, 1360)
        result.verify()
