from __future__ import annotations

import sqlite3
from bisect import bisect_left
from collections.abc import Iterator
from contextlib import closing, contextmanager
from itertools import accumulate, repeat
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
    _read_document,
    _RNG,
    _strict_membership,
)
from .profile import (
    AuthoredRecord,
    CardProfile,
    WorkInfo,
    attribute_sums,
    banded_scores,
    build_profile,
    load_records,
    work_information,
    work_positions,
)

_APPLICATION_ID = 0x48565641  # HVVA (separate from the player's database)
_SCHEMA_VERSION = 2
_SQLITE_SUFFIXES = {".sqlite3", ".sqlite", ".db"}
_SCHEMA = """
CREATE TABLE works (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    folded_title TEXT,
    size INTEGER NOT NULL,
    year INTEGER,
    media TEXT NOT NULL
);
CREATE TABLE cards (
    pos INTEGER PRIMARY KEY CHECK (pos > 0),
    id INTEGER NOT NULL UNIQUE CHECK (id > 0),
    tier INTEGER NOT NULL CHECK (tier BETWEEN 0 AND 4),
    name TEXT NOT NULL,
    ja TEXT NOT NULL,
    work_id INTEGER NOT NULL REFERENCES works(id),
    folded_name TEXT,
    folded_ja TEXT,
    work_rank INTEGER NOT NULL,
    gender TEXT NOT NULL,
    raw_score INTEGER,
    strict_score INTEGER
);
CREATE TABLE records (
    card_id INTEGER PRIMARY KEY REFERENCES cards(id),
    payload TEXT NOT NULL
);
"""
_PROFILE_SELECT = """
SELECT c.pos, c.work_rank, w.size, w.year, w.media, c.gender, c.raw_score, c.strict_score, r.payload
FROM cards c JOIN works w ON w.id = c.work_id LEFT JOIN records r ON r.card_id = c.id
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


def import_catalog(source: Path, destination: Path, *, records_path: Path | None = None) -> int:
    """Build a new SQLite catalog from JSON. Never overwrite an existing file."""
    if destination.suffix.lower() not in _SQLITE_SUFFIXES:
        raise ValueError("the SQLite output must end in .sqlite3, .sqlite, or .db")
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite {destination}")
    doc = _read_document(source)
    pool = CardPool.from_document(doc, strict_tiers=False)
    works = work_information(doc)
    columns = doc["cards"]
    work_titles = {index: card.work for index, card in zip(columns["work"], pool)}
    records = load_records(records_path) if records_path is not None else None
    raw_scores, strict_scores = repeat(None), repeat(None)
    if records is not None:
        totals = attribute_sums(columns["id"], records)
        tiers = columns["tier"]
        raw_scores = banded_scores(tiers, totals)
        strict_scores = banded_scores(_strict_membership(tiers), totals)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation closes the race between the existence check and the import.
    with destination.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(destination)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(_SCHEMA)
            conn.executemany(
                "INSERT INTO works VALUES (?, ?, ?, ?, ?, ?)",
                ((index, title, _folded(title), works[index].size, works[index].year, works[index].media)
                 for index, title in work_titles.items()),
            )
            conn.executemany(
                "INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ((pos, card.id, TIERS.index(card.tier), card.name, card.ja, work_id,
                  _folded(card.name), _folded(card.ja), work_rank, gender, raw_score, strict_score)
                 for pos, (card, (work_id, work_rank, gender), raw_score, strict_score)
                 in enumerate(zip(pool, work_positions(doc), raw_scores, strict_scores), 1)),
            )
            if records is not None:
                conn.executemany(
                    "INSERT INTO records VALUES (?, ?)",
                    ((cid, row.encode()) for cid, row in records.items() if pool.get(cid) is not None),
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
            if app_id != _APPLICATION_ID or version not in (1, _SCHEMA_VERSION):
                raise PoolFormatError("not a supported SQLite card catalog; import from cards.json")
            self._schema_version = version
            conn.execute(f"{_SELECT} LIMIT 0")
            if version == 2:
                conn.execute(f"{_PROFILE_SELECT} LIMIT 0")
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

    def __iter__(self) -> Iterator[Card]:
        with self._connect() as conn:
            for row in conn.execute(f"{_SELECT} ORDER BY c.pos"):
                yield self._card(row)

    def _card(self, row: tuple[int, str, str, str, int, int]) -> Card:
        card_id, name, ja, work, tier, pos = row
        # SQLite INTEGER affinity does not forbid nonnumeric text in non-rowid columns.
        if type(card_id) is not int or not 0 < card_id <= _MAX_CARD_ID:
            raise PoolFormatError("SQLite card catalog contains an invalid card ID")
        if self._strict:
            tier = len(TIERS) - 1 - bisect_left(self._cutoffs, pos)
        return Card(card_id, name, ja, work, TIERS[tier])

    def get(self, card_id: int) -> Card | None:
        if not 0 < card_id <= _MAX_CARD_ID:
            return None
        with self._connect() as conn:
            row = conn.execute(f"{_SELECT} WHERE c.id = ?", (card_id,)).fetchone()
        return self._card(row) if row else None

    def profile_for(self, card: Card) -> CardProfile:
        if not 0 < card.id <= _MAX_CARD_ID:
            return CardProfile()
        with self._connect() as conn:
            if self._schema_version == 1:
                row = conn.execute("SELECT pos FROM cards WHERE id = ?", (card.id,)).fetchone()
                return CardProfile(rank=row[0] if row else None)
            row = conn.execute(f"{_PROFILE_SELECT} WHERE c.id = ?", (card.id,)).fetchone()
        if row is None:
            return CardProfile()
        pos, work_rank, work_count, year, media, gender, raw_score, strict_score, payload = row
        score = strict_score if self._strict else raw_score
        record = AuthoredRecord.decode(payload) if payload is not None else None
        return build_profile(card.id, card.tier, pos, len(self), work_rank, WorkInfo(work_count, year, media),
                             gender, score, record)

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


def load_catalog(
    path: Path, *, strict_tiers: bool = True, with_profiles: bool = False, records_path: Path | None = None,
) -> CardPool | SQLiteCardPool:
    if path.suffix.lower() in _SQLITE_SUFFIXES:
        return SQLiteCardPool(path, strict_tiers=strict_tiers)
    return CardPool.load(path, strict_tiers=strict_tiers, with_profiles=with_profiles, records_path=records_path)
