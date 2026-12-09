from collections import Counter
from random import Random

import pytest

from nonebot_plugin_hvv_acgn.pool import CardPool, PoolFormatError


class FixedRoll(Random):
    def __init__(self, roll: int) -> None:
        self.roll = roll

    def randrange(self, stop):
        assert stop == 100
        return self.roll

    def choice(self, values):
        return values[0]


def test_strict_tiers_reassign_by_popularity_without_changing_counts(cards_path):
    strict = CardPool.load(cards_path)
    original = CardPool.load(cards_path, strict_tiers=False)
    assert len(strict) == len(original) == 7
    assert [strict.get(i).tier for i in range(101, 108)] == ["UR", "SSR", "SR", "R", "N", "N", "N"]
    assert original.get(101).tier == "N"
    assert Counter(strict.get(i).tier for i in range(101, 108)) == Counter(
        original.get(i).tier for i in range(101, 108)
    )


def test_level_one_basic_odds_and_first_draw(cards_path):
    pool = CardPool.load(cards_path)
    actual = Counter()
    for roll in range(100):
        drawn, = pool.draw_basic(rng=FixedRoll(roll))
        actual[drawn.tier] += 1
    assert actual == {"N": 51, "R": 30, "SR": 14, "SSR": 4, "UR": 1}
    first, = pool.draw_basic(first_draw=True, rng=FixedRoll(99))
    assert first.tier == "N"


def test_search_name_work_and_normalized_id(cards_path):
    pool = CardPool.load(cards_path)
    assert [c.id for c in pool.find(" 初音ミク ")] == [101]
    assert [c.id for c in pool.find("电子音乐")] == [101, 102]
    assert [c.id for c in pool.find("＃１０７")] == [107]
    assert pool.find("#99999") == ()
    assert pool.find("#bad") == ()
    assert pool.find("   ") == ()
    assert len(pool.find("测试动画", limit=2)) == 2


def test_numeric_title_is_not_treated_as_card_id(card_document):
    card_document["works"][0][1] = "86-不存在的战区"
    assert [c.id for c in CardPool.from_document(card_document).find("86")] == [101, 102]


@pytest.mark.parametrize("column, value", [("id", 101), ("work", -1), ("tier", 8), ("name", None)])
def test_rejects_bad_columns(card_document, column, value):
    card_document["cards"][column][1] = value
    with pytest.raises(PoolFormatError):
        CardPool.from_document(card_document)


def test_rejects_escaped_surrogate(card_document):
    card_document["cards"]["name"][0] = "\ud800"
    with pytest.raises(PoolFormatError, match="invalid Unicode"):
        CardPool.from_document(card_document)


def test_rejects_invalid_json(tmp_path):
    path = tmp_path / "cards.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(PoolFormatError, match="valid UTF-8 JSON"):
        CardPool.load(path)
