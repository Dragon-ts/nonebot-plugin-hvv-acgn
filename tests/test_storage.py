from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

from nonebot_plugin_hvv_acgn.pool import Card
from nonebot_plugin_hvv_acgn.storage import GameStore

PLAYER = ("OneBot V11", "123")
OTHER = ("OneBot V11", "456")
OTHER_ADAPTER = ("other adapter", "123")
TODAY = date(2026, 12, 9)
CARD = Card(42, "测试角色", "", "测试动画", "N")


@pytest.fixture
def store(tmp_path):
    value = GameStore(tmp_path / "game.sqlite3")
    value.initialize()
    return value


def test_claim_is_once_per_date_and_isolated(store):
    assert store.claim(PLAYER, TODAY) == (10, 10)
    assert store.claim(PLAYER, TODAY) == (0, 10)
    assert store.claim(PLAYER, TODAY + timedelta(days=1)) == (1, 11)
    assert store.claim(OTHER, TODAY) == (10, 10)
    assert store.claim(OTHER_ADAPTER, TODAY) == (10, 10)


def test_concurrent_claim_open_and_duplicate_counts(store):
    first_draw_flags = []

    def draw(first_draw):
        first_draw_flags.append(first_draw)
        return (CARD,)

    with ThreadPoolExecutor(max_workers=8) as executor:
        claims = list(executor.map(lambda _: store.claim(PLAYER, TODAY), range(12)))
        assert sorted(count for count, _ in claims) == [0] * 11 + [10]
        opens = list(executor.map(lambda _: store.open_pack(PLAYER, draw), range(12)))

    assert sorted(result.packs_left for result in opens if result is not None) == list(range(10))
    assert first_draw_flags == [True] + [False] * 9
    page = GameStore(store.path).collection_page(PLAYER, 991)
    assert (page.unique, page.copies, page.packs, page.page, page.pages) == (1, 10, 0, 1, 1)
    assert page.entries == ((CARD.id, 10),)
    assert store.owned(PLAYER, [CARD.id, 99]) == {CARD.id: 10}
    assert store.owned(OTHER, [CARD.id]) == store.owned(OTHER_ADAPTER, [CARD.id]) == {}


def test_open_rolls_back_pack_if_draw_fails(store):
    assert store.open_pack(PLAYER, lambda _: (CARD,)) is None
    store.claim(PLAYER, TODAY)

    def boom(_):
        raise ValueError("draw failed")

    with pytest.raises(ValueError, match="draw failed"):
        store.open_pack(PLAYER, boom)
    page = store.collection_page(PLAYER, 1)
    assert page.packs == 10
    assert page.entries == ()
    assert store.open_pack(PLAYER, lambda _: (CARD,)).packs_left == 9


def test_collection_pagination(store):
    store.claim(PLAYER, TODAY)
    for card_id in (44, 42, 43):
        store.open_pack(PLAYER, lambda _: (Card(card_id, "名称", "", "作品", "N"),))
    first = store.collection_page(PLAYER, 1, page_size=2)
    last = store.collection_page(PLAYER, 999, page_size=2)
    assert first.entries == ((42, 1), (43, 1))
    assert last.entries == ((44, 1),) and last.page == last.pages == 2
