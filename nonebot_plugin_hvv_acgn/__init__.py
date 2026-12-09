from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from nonebot import get_plugin_config, logger, on_command, require
from nonebot.adapters import Bot, Event, Message
from nonebot.adapters.onebot.v11 import Bot as OneBotV11Bot
from nonebot.adapters.onebot.v11 import GroupMessageEvent
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from pydantic import ValidationError

from hvv_acgn_catalog import CardPool, PoolFormatError, SQLiteCardPool, load_catalog

from .config import Config
from .storage import GameStore, Player

require("nonebot_plugin_localstore")
import nonebot_plugin_localstore as localstore

_POOL_READ_ERROR = "卡池读取失败，请管理员检查 HVV_ACGN_CARDS_PATH 下的卡池文件。"
_USAGE = """四万分之一 · 指令
/领包 — 初次领取 10 个基础包，之后每天可领 1 个
/开包 — 消耗 1 个基础包，抽 1 张卡
/图鉴 [页码] — 查看卡片和收集进度
/查卡 角色名、作品名或 #角色 ID — 查询卡片和持有数量"""

__plugin_meta__ = PluginMetadata(
    name="四万分之一",
    description="ACGN 角色抽卡与收集图鉴（文字版）",
    usage=_USAGE,
    type="application",
    homepage="https://github.com/Dragon-ts/nonebot-plugin-hvv-acgn",
    config=Config,
    supported_adapters={"~onebot.v11"},
)


def _is_onebot_v11(bot: Bot) -> bool:
    return isinstance(bot, OneBotV11Bot)


_OPTIONS = {"rule": _is_onebot_v11, "priority": 10, "block": True, "force_whitespace": True}
_help = on_command("四万分之一", **_OPTIONS)
_claim = on_command("领包", aliases={"四万领包"}, **_OPTIONS)
_open = on_command("开包", aliases={"四万开包"}, **_OPTIONS)
_binder = on_command("图鉴", aliases={"四万图鉴"}, **_OPTIONS)
_search = on_command("查卡", aliases={"四万查卡"}, **_OPTIONS)


@dataclass(frozen=True, slots=True)
class _Game:
    pool: CardPool | SQLiteCardPool
    store: GameStore


class _PoolUnavailable(Exception):
    pass


_game: _Game | None = None
_game_lock = asyncio.Lock()


def _load_game(config: Config) -> _Game:
    cards_path = config.hvv_acgn_cards_path
    db_path = config.hvv_acgn_db_path or localstore.get_plugin_data_file("game.sqlite3")
    try:
        if cards_path.resolve() == db_path.resolve() or (
            db_path.exists() and cards_path.samefile(db_path)
        ):
            raise _PoolUnavailable("卡池和玩家存档不能使用同一个文件。")
        pool = load_catalog(cards_path, strict_tiers=config.hvv_acgn_strict_tiers)
    except FileNotFoundError as exc:
        raise _PoolUnavailable("找不到卡池，请管理员配置 HVV_ACGN_CARDS_PATH。") from exc
    except (OSError, PoolFormatError) as exc:
        raise _PoolUnavailable(_POOL_READ_ERROR) from exc
    store = GameStore(db_path)
    store.initialize()
    return _Game(pool, store)


async def _get_game() -> _Game:
    global _game
    if _game is None:
        async with _game_lock:
            if _game is None:
                _game = await asyncio.to_thread(_load_game, get_plugin_config(Config))
    return _game


async def _play(bot: Bot, event: Event, action: Callable[[_Game, Player], str]) -> str:
    if isinstance(event, GroupMessageEvent) and event.anonymous is not None:
        return "请关闭匿名后再使用游戏指令。"
    try:
        user_id = event.get_user_id()
    except (NotImplementedError, ValueError):
        return "当前消息无法识别玩家。"
    if not user_id:
        return "当前消息无法识别玩家。"
    try:
        game = await _get_game()
        return await asyncio.to_thread(action, game, (bot.adapter.get_name(), user_id))
    except _PoolUnavailable as exc:
        logger.warning("四万分之一：{} ({})", exc, exc.__cause__)
        return str(exc)
    except PoolFormatError:
        logger.exception("四万分之一：卡池查询失败")
        return _POOL_READ_ERROR
    except ValidationError as exc:
        logger.warning("四万分之一：配置校验失败 ({})", [error["loc"] for error in exc.errors()])
        return "设置无效，请管理员检查 HVV_ACGN_* 配置。"
    except (OSError, sqlite3.Error):
        logger.exception("四万分之一：存档操作失败")
        return "存档操作失败，请稍后再试或联系管理员。"


def _claim_text(game: _Game, player: Player) -> str:
    granted, packs = game.store.claim(player)
    if not granted:
        return f"今天已经领过了。你还有 {packs} 个基础包。"
    return f"领取了 {granted} 个基础包，现在有 {packs} 个。发送 /开包 抽卡。"


def _open_text(game: _Game, player: Player) -> str:
    opened = game.store.open_pack(player, game.pool.draw_basic)
    if opened is None:
        return "没有基础包了，发送 /领包 领取。"
    card = opened.cards[0]
    return f"抽到了 {card.label}\n已记入图鉴；剩余基础包 {opened.packs_left} 个。"


def _binder_text(game: _Game, player: Player, page: int) -> str:
    result = game.store.collection_page(player, page)
    summary = (f"图鉴：收录 {result.unique:,} 种 / 当前卡池 {len(game.pool):,} 种"
               f"，共持有 {result.copies:,} 张\n基础包：{result.packs} 个")
    if not result.entries:
        return summary + "\n图鉴还空着。发送 /领包，再用 /开包 抽卡。"
    lines = [summary, f"第 {result.page}/{result.pages} 页"]
    for card_id, copies in result.entries:
        card = game.pool.get(card_id)
        label = card.label if card else f"#{card_id}（已不在当前卡池）"
        lines.append(f"{label} ×{copies}")
    return "\n".join(lines)


def _search_text(game: _Game, player: Player, query: str) -> str:
    cards = game.pool.find(query)
    if not cards:
        return "没有找到卡片。试试角色中文名、日文名、作品名或 #角色ID。"
    owned = game.store.owned(player, [card.id for card in cards])
    lines = ["查卡结果（最多 5 条）："]
    for card in cards:
        copies = owned.get(card.id, 0)
        status = f"已收录 ×{copies}" if copies else "未收录"
        lines.append(f"{card.label} (#{card.id}) · {status}")
    return "\n".join(lines)


@_help.handle()
async def _handle_help() -> None:
    await _help.finish(_USAGE)


@_claim.handle()
async def _handle_claim(bot: Bot, event: Event) -> None:
    await _claim.finish(await _play(bot, event, _claim_text))


@_open.handle()
async def _handle_open(bot: Bot, event: Event) -> None:
    await _open.finish(await _play(bot, event, _open_text))


@_binder.handle()
async def _handle_binder(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    raw = args.extract_plain_text().strip()
    if raw and (len(raw) > 9 or not raw.isdecimal() or int(raw) < 1):
        await _binder.finish("用法：/图鉴 [页码]，页码是正整数。")
    page = int(raw) if raw else 1
    await _binder.finish(await _play(bot, event, lambda game, player: _binder_text(game, player, page)))


@_search.handle()
async def _handle_search(bot: Bot, event: Event, args: Message = CommandArg()) -> None:
    query = args.extract_plain_text().strip()
    if not query or len(query) > 100:
        await _search.finish("用法：/查卡 初音未来（关键词最长 100 字）")
    await _search.finish(await _play(bot, event, lambda game, player: _search_text(game, player, query)))
