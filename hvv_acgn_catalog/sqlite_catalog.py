from __future__ import annotations

import sqlite3
from bisect import bisect_left
from collections.abc import Iterator
from contextlib import closing, contextmanager
from itertools import accumulate
from pathlib import Path, PurePath
from random import Random

from .pool import (
    TIERS,
    Card,
    CardPool,
    PoolFormatError,
    _basic_tier,
    _key,
    _MAX_CARD_ID,
    _query_id,
    _RNG,
)

_APPLICATION_ID = 0x48565641  # HVVA (separate from the player's database)
_SCHEMA_VERSION = 1
_SQLITE_SUFFIXES = {".sqlite3", ".sqlite", ".db"}
_SCHEMA = """
CREATE TABLE works (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    folded_title TEXT
);
CREATE TABLE cards (
    pos INTEGER PRIMARY KEY CHECK (pos > 0),
    id INTEGER NOT NULL UNIQUE CHECK (id > 0),
    tier INTEGER NOT NULL CHECK (tier BETWEEN 0 AND 4),
    name TEXT NOT NULL,
    ja TEXT NOT NULL,
    work_id INTEGER NOT NULL REFERENCES works(id),
    folded_name TEXT,
    folded_ja TEXT
);
"""
_SELECT = """
SELECT c.id, c.name, c.ja, w.title, c.tier, c.pos
FROM cards c JOIN works w ON w.id = c.work_id
"""
_NAME = "COALESCE(c.folded_name, c.name)"
_JA = "COALESCE(c.folded_ja, c.ja)"
_WORK = "COALESCE(w.folded_title, w.title)"
_FIND = f"""{_SELECT}
WHERE instr({_NAME}, :query) OR instr({_JA}, :query) OR instr({_WORK}, :query)
ORDER BY ({_NAME} = :query OR {_JA} = :query) DESC, c.pos
LIMIT :limit
"""


def _folded(label: str) -> str | None:
    # Don't repeat the common case in which the display label is already normalized.
    key = _key(label)
    return key if key != label else None


def import_catalog(source: Path, destination: Path) -> int:
    """Build a new SQLite catalog from JSON. Never overwrite an existing file."""
    if destination.suffix.lower() not in _SQLITE_SUFFIXES:
        raise ValueError("the SQLite output must end in .sqlite3, .sqlite, or .db")
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite {destination}")
    pool = CardPool.load(source, strict_tiers=False)
    works = dict.fromkeys(card.work for card in pool)
    work_ids = {title: i for i, title in enumerate(works, start=1)}
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation closes the race between the existence check and the import.
    with destination.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(destination)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(_SCHEMA)
            conn.executemany(
                "INSERT INTO works VALUES (?, ?, ?)",
                ((work_id, title, _folded(title)) for title, work_id in work_ids.items()),
            )
            conn.executemany(
                "INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ((pos, card.id, TIERS.index(card.tier), card.name, card.ja,
                  work_ids[card.work], _folded(card.name), _folded(card.ja))
                 for pos, card in enumerate(pool, start=1)),
            )
            conn.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
            conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return len(pool)


def _read_only_uri(path: PurePath) -> str:
    uri = path.as_uri()
    if uri.startswith("file://") and not uri.startswith("file:///"):
        # UNC paths must be in the path, not the authority, for standard SQLite builds.
        uri = "file:////" + uri.removeprefix("file://")
    return uri + "?mode=ro"


class SQLiteCardPool:
    """Read an imported pool on demand; hold only tier counts in Python memory."""

    def __init__(self, path: Path, *, strict_tiers: bool = True) -> None:
        if not path.is_file():
            raise FileNotFoundError(path)
        self._uri = _read_only_uri(path.resolve())
        self._strict = strict_tiers
        with self._connect() as conn:
            app_id, = conn.execute("PRAGMA application_id").fetchone()
            version, = conn.execute("PRAGMA user_version").fetchone()
            if app_id != _APPLICATION_ID or version != _SCHEMA_VERSION:
                raise PoolFormatError("not a supported SQLite card catalog; import from cards.json")
            conn.execute(f"{_SELECT} LIMIT 0")
            counts = conn.execute(
                "SELECT tier, COUNT(*) FROM cards GROUP BY tier ORDER BY tier"
            ).fetchall()
            first, = conn.execute("SELECT MIN(pos) FROM cards").fetchone()
            last, = conn.execute("SELECT MAX(pos) FROM cards").fetchone()
        if [tier for tier, _ in counts] != list(range(len(TIERS))):
            raise PoolFormatError("SQLite card catalog must contain cards in every rarity tier")
        self._counts = tuple(count for _, count in counts)
        self._cutoffs = tuple(accumulate(reversed(self._counts)))
        if first != 1 or last != len(self):
            raise PoolFormatError("SQLite card catalog has invalid popularity ranks")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # Separate read-only connections are safe to use in NoneBot worker threads.
        try:
            with closing(sqlite3.connect(self._uri, uri=True, timeout=10)) as conn:
                yield conn
        except sqlite3.Error as exc:
            raise PoolFormatError("could not read SQLite card catalog") from exc

    def __len__(self) -> int:
        return self._cutoffs[-1]

    def _card(self, row: tuple[int, str, str, str, int, int]) -> Card:
        card_id, name, ja, work, tier, pos = row
        if self._strict:
            tier = len(TIERS) - 1 - bisect_left(self._cutoffs, pos)
        return Card(card_id, name, ja, work, TIERS[tier])

    def get(self, card_id: int) -> Card | None:
        if not 0 < card_id <= _MAX_CARD_ID:
            return None
        with self._connect() as conn:
            row = conn.execute(f"{_SELECT} WHERE c.id = ?", (card_id,)).fetchone()
        return self._card(row) if row else None

    def draw_basic(self, first_draw: bool = False, *, rng: Random = _RNG) -> tuple[Card, ...]:
        tier = _basic_tier(first_draw, rng)
        offset = rng.choice(range(self._counts[tier]))
        with self._connect() as conn:
            if self._strict:
                pos = self._cutoffs[len(TIERS) - 1 - tier] - self._counts[tier] + 1 + offset
                row = conn.execute(f"{_SELECT} WHERE c.pos = ?", (pos,)).fetchone()
            else:
                row = conn.execute(
                    f"{_SELECT} WHERE c.pos = (SELECT pos FROM cards WHERE tier = ? "
                    "ORDER BY pos LIMIT 1 OFFSET ?)", (tier, offset),
                ).fetchone()
        if row is None:
            raise PoolFormatError("could not draw a card from the SQLite catalog")
        return (self._card(row),)

    def find(self, query: str, limit: int = 5) -> tuple[Card, ...]:
        query = _key(query)
        if not query or limit < 1:
            return ()
        if query.startswith("#"):
            card_id = _query_id(query)
            card = self.get(card_id) if card_id is not None else None
            return (card,) if card else ()
        with self._connect() as conn:
            rows = conn.execute(_FIND, {"query": query, "limit": min(limit, len(self))})
            return tuple(self._card(row) for row in rows)


def load_catalog(path: Path, *, strict_tiers: bool = True) -> CardPool | SQLiteCardPool:
    if path.suffix.lower() in _SQLITE_SUFFIXES:
        return SQLiteCardPool(path, strict_tiers=strict_tiers)
    return CardPool.load(path, strict_tiers=strict_tiers)
