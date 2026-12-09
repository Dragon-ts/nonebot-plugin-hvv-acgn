from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .pool import Card

Player = tuple[str, str]  # adapter name, user ID


@dataclass(frozen=True, slots=True)
class OpenedPack:
    cards: tuple[Card, ...]
    packs_left: int


@dataclass(frozen=True, slots=True)
class CollectionPage:
    unique: int
    copies: int
    packs: int
    page: int
    pages: int
    entries: tuple[tuple[int, int], ...]


class GameStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS players (
                    platform TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    packs INTEGER NOT NULL CHECK(packs >= 0),
                    last_claim TEXT NOT NULL,
                    PRIMARY KEY (platform, user_id)
                );
                CREATE TABLE IF NOT EXISTS collection (
                    platform TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    card_id INTEGER NOT NULL,
                    copies INTEGER NOT NULL CHECK(copies > 0),
                    PRIMARY KEY (platform, user_id, card_id),
                    FOREIGN KEY (platform, user_id) REFERENCES players(platform, user_id)
                        ON DELETE CASCADE
                );
            """)

    def claim(self, player: Player, today: date | None = None) -> tuple[int, int]:
        """Return the number granted (10 on signup, then one per day) and total packs."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            day = (today if today is not None else date.today()).isoformat()
            row = conn.execute(
                "SELECT packs, last_claim FROM players WHERE platform = ? AND user_id = ?",
                player,
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO players (platform, user_id, packs, last_claim) VALUES (?, ?, 10, ?)",
                    (*player, day),
                )
                return 10, 10
            packs, last_claim = row
            if last_claim >= day:
                return 0, packs
            conn.execute(
                """UPDATE players SET packs = packs + 1, last_claim = ?
                   WHERE platform = ? AND user_id = ?""",
                (day, *player),
            )
            return 1, packs + 1

    def open_pack(
        self, player: Player, draw: Callable[[bool], tuple[Card, ...]]
    ) -> OpenedPack | None:
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            spent = conn.execute(
                """UPDATE players SET packs = packs - 1
                   WHERE platform = ? AND user_id = ? AND packs > 0""",
                player,
            )
            if spent.rowcount == 0:
                return None

            first_draw = conn.execute(
                "SELECT 1 FROM collection WHERE platform = ? AND user_id = ? LIMIT 1", player
            ).fetchone() is None
            cards = draw(first_draw)
            if not cards:
                raise ValueError("A pack must contain at least one card")
            counts = Counter(card.id for card in cards)
            conn.executemany(
                """INSERT INTO collection (platform, user_id, card_id, copies)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(platform, user_id, card_id) DO UPDATE SET
                     copies = collection.copies + excluded.copies""",
                [(*player, card_id, copies) for card_id, copies in counts.items()],
            )
            return OpenedPack(cards, self._packs(conn, player))

    def collection_page(
        self, player: Player, page: int, page_size: int = 8
    ) -> CollectionPage:
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN")  # count and page should see the same snapshot
            unique, copies = conn.execute(
                """SELECT COUNT(*), COALESCE(SUM(copies), 0) FROM collection
                   WHERE platform = ? AND user_id = ?""",
                player,
            ).fetchone()
            pages = max(1, (unique + page_size - 1) // page_size)
            page = min(max(1, page), pages)
            entries = tuple(conn.execute(
                """SELECT card_id, copies FROM collection WHERE platform = ? AND user_id = ?
                   ORDER BY card_id LIMIT ? OFFSET ?""",
                (*player, page_size, (page - 1) * page_size),
            ))
            return CollectionPage(unique, copies, self._packs(conn, player), page, pages, entries)

    def owned(self, player: Player, card_ids: Sequence[int]) -> dict[int, int]:
        if not card_ids:
            return {}
        placeholders = ",".join("?" for _ in card_ids)
        with closing(self._connect()) as conn:
            return dict(conn.execute(
                f"""SELECT card_id, copies FROM collection
                    WHERE platform = ? AND user_id = ? AND card_id IN ({placeholders})""",
                (*player, *card_ids),
            ))

    @staticmethod
    def _packs(conn: sqlite3.Connection, player: Player) -> int:
        row = conn.execute(
            "SELECT packs FROM players WHERE platform = ? AND user_id = ?", player
        ).fetchone()
        return row[0] if row else 0
