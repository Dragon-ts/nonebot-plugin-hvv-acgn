import asyncio
import base64
import io
import json
import sys
from itertools import count
from unittest.mock import Mock

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter, Bot, GroupMessageEvent, Message
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.message import handle_event

from nonebot_plugin_hvv_acgn.catalog import CardPool, import_catalog

from nonebot_plugin_hvv_acgn import _plugin as plugin


class CaptureBot(Bot):
    def __init__(self, *, reject_images: bool = False) -> None:
        adapter = Mock(spec=Adapter)
        adapter.get_name.return_value = "OneBot V11"
        super().__init__(adapter, "11001")
        self.sent: list[Message] = []
        self.reject_images = reject_images
        self._message_ids = count(1)

    async def send(self, event, message, **kwargs):
        msg = Message(message)
        if self.reject_images and any(segment.type == "image" for segment in msg):
            raise ActionFailed(retcode=100, message="synthetic adapter rejection")
        self.sent.append(msg)

    async def say(self, text: str, *, user: int = 1234, group: int = 1008) -> str:
        before = len(self.sent)
        msg = Message(text)
        await handle_event(self, GroupMessageEvent(
            time=1, self_id=int(self.self_id), post_type="message", sub_type="normal",
            user_id=user, message_type="group", message_id=next(self._message_ids), message=msg,
            original_message=msg.copy(), raw_message=text, font=0, sender={"user_id": user},
            group_id=group,
        ))
        assert len(self.sent) == before + 1
        return self.sent[-1].extract_plain_text()


@pytest.fixture
def configure(tmp_path, monkeypatch):
    def apply(cards_path, *, art_dir=None, font_path=None, records_path=None, ur_template_dir=None, summary_dir=None):
        config = nonebot.get_driver().config
        monkeypatch.setattr(config, "hvv_acgn_cards_path", cards_path, raising=False)
        monkeypatch.setattr(plugin, "_DB_PATH", tmp_path / "bot.sqlite3")
        monkeypatch.setattr(config, "hvv_acgn_art_dir", art_dir, raising=False)
        monkeypatch.setattr(config, "hvv_acgn_font_path", font_path, raising=False)
        monkeypatch.setattr(config, "hvv_acgn_records_path", records_path, raising=False)
        monkeypatch.setattr(config, "hvv_acgn_ur_template_dir", ur_template_dir, raising=False)
        monkeypatch.setattr(config, "hvv_acgn_summary_dir", summary_dir, raising=False)
        monkeypatch.setattr(plugin, "_CACHE_DIR", tmp_path / "cache" / "card-images")
        monkeypatch.setattr(plugin, "_game", None)
    return apply


@pytest.mark.parametrize("use_sqlite", (False, True), ids=("json", "sqlite"))
def test_onebot_commands_with_real_matchers(cards_path, configure, use_sqlite):
    if use_sqlite:
        catalog = cards_path.with_suffix(".sqlite3")
        import_catalog(cards_path, catalog)
        cards_path.unlink()
        configure(catalog)
    else:
        configure(cards_path)

    async def run():
        bot = CaptureBot()
        assert "/领包" in await bot.say("/四万分之一")
        assert "没有基础包" in await bot.say("/开包")
        assert "领取了 10 个" in await bot.say("/领包")
        assert "今天已经领过" in await bot.say("/四万领包", group=1009)
        assert "未收录" in await bot.say("/查卡 初音ミク")
        assert "[N]" in await bot.say("/开包")
        assert "收录 1 种 / 当前卡池 7 种" in await bot.say("/图鉴 2", group=1009)
        assert "图鉴还空着" in await bot.say("/图鉴", user=5678)
        assert "页码是正整数" in await bot.say("/图鉴 0")
        assert "用法" in await bot.say("/查卡")
        assert "没有找到" in await bot.say("/查卡 #999999")

    asyncio.run(run())


def test_default_database_uses_localstore(cards_path, tmp_path, monkeypatch):
    assert plugin._DB_PATH.name == 'game.sqlite3'
    assert plugin._DB_PATH.parent.name == 'nonebot_plugin_hvv_acgn'
    monkeypatch.setattr(plugin, '_DB_PATH', tmp_path / 'nonebot_plugin_hvv_acgn' / 'game.sqlite3')
    monkeypatch.setattr(plugin.localstore, 'get_plugin_data_file', lambda *_: pytest.fail('repeated lookup'))
    game = plugin._load_game(plugin.Config(hvv_acgn_cards_path=cards_path))
    assert game.store.path == tmp_path / "nonebot_plugin_hvv_acgn" / "game.sqlite3"
    assert game.store.path.is_file()


def test_existing_save_survives_pool_format_switch(cards_path, tmp_path, monkeypatch):
    monkeypatch.setattr(plugin, '_DB_PATH', tmp_path / 'game.sqlite3')
    player = ("OneBot V11", "1234")
    before = plugin._load_game(plugin.Config(hvv_acgn_cards_path=cards_path))
    assert before.store.claim(player) == (10, 10)
    before.store.open_pack(player, before.pool.draw_basic)
    expected = plugin._binder_text(before, player, 1)

    catalog = cards_path.with_suffix(".sqlite3")
    import_catalog(cards_path, catalog)
    original = catalog.read_bytes()
    after = plugin._load_game(plugin.Config(hvv_acgn_cards_path=catalog))
    assert after.store.collection_page(player, 1).packs == 9
    assert plugin._binder_text(after, player, 1) == expected
    assert catalog.read_bytes() == original


@pytest.mark.parametrize("hardlink", (False, True))
def test_cannot_point_save_at_catalog(cards_path, hardlink, monkeypatch):
    catalog = cards_path.with_suffix(".sqlite3")
    import_catalog(cards_path, catalog)
    save = catalog
    if hardlink:
        save = catalog.with_name("game.sqlite3")
        try:
            save.hardlink_to(catalog)
        except (NotImplementedError, OSError):
            pytest.skip("hard links are unavailable on this filesystem")
    before = catalog.read_bytes()
    with pytest.raises(plugin._PoolUnavailable, match="不能使用同一个文件"):
        monkeypatch.setattr(plugin, '_DB_PATH', save)
        plugin._load_game(plugin.Config(hvv_acgn_cards_path=catalog))
    assert catalog.read_bytes() == before


def test_missing_pool_explains_config(tmp_path, configure):
    configure(tmp_path / "missing.json")

    async def run():
        bot = CaptureBot()
        assert "HVV_ACGN_CARDS_PATH" in await bot.say("/领包")

    asyncio.run(run())


def test_invalid_config_explains_setting(cards_path, configure, monkeypatch):
    configure(cards_path)
    monkeypatch.setattr(nonebot.get_driver().config, "hvv_acgn_strict_tiers", "invalid", raising=False)

    async def run():
        bot = CaptureBot()
        assert "检查 HVV_ACGN_* 配置" in await bot.say("/领包")

    asyncio.run(run())


@pytest.mark.parametrize("use_sqlite,reject_images", [(False, False), (True, False), (True, True)],
                         ids=("json", "sqlite", "adapter-rejects-image"))
def test_open_sends_real_onebot_image_and_commits(
    cards_path, configure, tmp_path, local_font, use_sqlite, reject_images, monkeypatch,
):
    image = pytest.importorskip("PIL.Image")
    from nonebot_plugin_hvv_acgn import render_card as renderer

    art = tmp_path / "assets" / "cards"
    art.mkdir(parents=True)
    summary_dir = tmp_path / "summary"
    summary_dir.mkdir()
    shards = {}
    notes = []
    card_note = renderer._card_note

    def record_note(profile):
        note = card_note(profile)
        notes.append(note)
        return note

    monkeypatch.setattr(renderer, "_card_note", record_note)
    for card in CardPool.load(cards_path):
        image.new("RGB", (84, 120), (80, card.id, 200)).save(art / f"{card.id}.webp")
        shards.setdefault(card.id % 256, {})[str(card.id)] = "这是本地简介。"
    for shard, summaries in shards.items():
        (summary_dir / f"{shard:02x}.json").write_text(json.dumps(summaries), encoding="utf-8")
    catalog = cards_path
    if use_sqlite:
        catalog = cards_path.with_suffix(".sqlite3")
        import_catalog(cards_path, catalog)
        cards_path.unlink()
    # Bad optional records must not disable JSON artwork or change SQLite reading.
    configure(catalog, art_dir=art.parent, font_path=local_font, records_path=tmp_path / "missing-sr.json",
              summary_dir=summary_dir)

    async def run():
        bot = CaptureBot(reject_images=reject_images)
        assert "领取了 10 个" in await bot.say("/领包")
        reply = await bot.say("/开包")
        assert "剩余基础包 9 个" in reply
        assert notes == [("简介", "这是本地简介。")]
        if reject_images:
            assert "抽到了 [N]" in reply
            assert all(segment.type == "text" for segment in bot.sent[-1])
        else:
            segment = bot.sent[-1][0]
            assert segment.type == "image"
            assert segment.data["file"].startswith("base64://")
            with image.open(io.BytesIO(base64.b64decode(segment.data["file"][9:]))) as jpeg:
                assert jpeg.format == "JPEG" and jpeg.width > 400
                jpeg.load()
        assert "共持有 1 张" in await bot.say("/图鉴")
        assert len(list((tmp_path / "cache").rglob("card-*.jpg"))) == 1

    asyncio.run(run())


def test_open_sends_original_ur_as_png(cards_path, configure, tmp_path, monkeypatch, local_font, ur_template_dir):
    image = pytest.importorskip("PIL.Image")
    pytest.importorskip("fontTools")
    art = tmp_path / "assets" / "ur-bgm"
    art.mkdir(parents=True)
    image.new("RGB", (90, 120), "#ee6699").save(art / "101.webp")
    monkeypatch.setattr(CardPool, "draw_basic", lambda pool, _: (pool.get(101),))
    configure(cards_path, art_dir=art.parent, font_path=local_font, ur_template_dir=ur_template_dir)

    async def run():
        bot = CaptureBot()
        await bot.say("/领包")
        assert "剩余基础包 9 个" in await bot.say("/开包")
        segment = bot.sent[-1][0]
        assert segment.type == "image"
        data = base64.b64decode(segment.data["file"].removeprefix("base64://"))
        with image.open(io.BytesIO(data)) as png:
            assert png.format == "PNG" and png.size == (544, 1360)
            png.load()
        assert "共持有 1 张" in await bot.say("/图鉴")
        cached = list((tmp_path / "cache").rglob("card-*.png"))
        assert len(cached) == 1 and cached[0].read_bytes() == data

    asyncio.run(run())


@pytest.mark.parametrize("failure", ("no-pillow", "raised"))
def test_open_text_fallback_still_commits(cards_path, configure, monkeypatch, tmp_path, failure):
    configure(cards_path, art_dir=tmp_path)
    if failure == "no-pillow":
        monkeypatch.setitem(sys.modules, "nonebot_plugin_hvv_acgn.render_card", None)
    else:
        class BrokenRenderer:
            def render(self, card, lookup):
                raise RuntimeError("render failure after the transaction")
        monkeypatch.setattr(plugin, "_load_images", lambda config: BrokenRenderer())

    async def run():
        bot = CaptureBot()
        await bot.say("/领包")
        reply = await bot.say("/开包")
        assert "抽到了 [N]" in reply and "剩余基础包 9 个" in reply
        assert all(segment.type == "text" for segment in bot.sent[-1])
        assert "共持有 1 张" in await bot.say("/图鉴")

    asyncio.run(run())
