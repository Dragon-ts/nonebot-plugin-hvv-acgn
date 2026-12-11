"""On-demand lookup of optional, operator-supplied synopsis shards."""
from __future__ import annotations

import json
import os
import re
import stat
from collections import OrderedDict
from pathlib import Path
from threading import Lock

_MAX_SHARD_BYTES = 2 * 1024 * 1024
_MAX_CACHED_SHARDS = 8
_MAX_SUMMARY_CHARS = 1600
_SURROGATES = re.compile(r"[\ud800-\udfff]")
_OPEN_FLAGS = (
    os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
)


def _is_small_file(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_size <= _MAX_SHARD_BYTES


def _read_rows(path: Path) -> dict[str, str]:
    with os.fdopen(os.open(path, _OPEN_FLAGS), "rb") as file:
        # Recheck the actual file, and cap the read even if it grows after the check.
        if not _is_small_file(os.fstat(file.fileno())):
            return {}
        data = file.read(_MAX_SHARD_BYTES + 1)
    if len(data) > _MAX_SHARD_BYTES:
        return {}
    try:
        document = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(document, dict):
        return {}
    return {key: text for key, text in document.items() if isinstance(text, str)}


class LocalSummaries:
    """Read decimal-ID synopses from the two-digit hex JSON shards in directory."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._shards: OrderedDict[int, tuple[tuple[int, int, int, int], dict[str, str]]] = OrderedDict()
        self._lock = Lock()

    def get(self, card_id: int) -> str:
        if type(card_id) is not int or card_id <= 0:
            return ""
        try:
            key = str(card_id)
        except ValueError:  # An enormous integer can exceed Python's conversion limit.
            return ""
        shard = card_id % 256
        path = self._directory / f"{shard:02x}.json"
        with self._lock:
            try:
                info = path.lstat()  # Never use a symlink as a shard.
                if not _is_small_file(info):
                    self._shards.pop(shard, None)
                    return ""
                stamp = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
                cached = self._shards.get(shard)
                if cached is None or cached[0] != stamp:
                    cached = stamp, _read_rows(path)
                    self._shards[shard] = cached
            except (OSError, ValueError):
                self._shards.pop(shard, None)
                return ""
            self._shards.move_to_end(shard)
            if len(self._shards) > _MAX_CACHED_SHARDS:
                self._shards.popitem(last=False)
            text = cached[1].get(key, "")
        return " ".join(_SURROGATES.sub("", text).split())[:_MAX_SUMMARY_CHARS].rstrip()
