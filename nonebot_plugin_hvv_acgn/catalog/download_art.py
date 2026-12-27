"""Prepare local WebP artwork for the plugin without starting NoneBot."""
from __future__ import annotations

import argparse
import os
import stat
import time
from collections.abc import Generator, Iterable
from contextlib import ExitStack
from http.client import HTTPException
from itertools import islice
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, OpenerDirector, Request, build_opener

from .pool import _MAX_CARD_ID
from .profile import TIERS
from .sqlite_catalog import load_catalog

_ART_BASE = "https://binbilibili.github.io/hvv-ACGN100b/assets"
_MAX_BYTES = 8 * 1024 * 1024
_MIN_INTERVAL = 1.0
_TIMEOUT = 12
_DEFAULT_LIMIT = 20


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Fetch only the mirror's public HTTPS paths; never follow an off-site redirect.
        return None


def _positive_int(value: str) -> int:
    if 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
        number = int(value)
        if 0 < number <= _MAX_CARD_ID:
            return number
    raise argparse.ArgumentTypeError("expected a positive integer")


def _valid_webp(data: bytes) -> bool:
    if (not 20 < len(data) <= _MAX_BYTES or data[:4] != b"RIFF" or data[8:12] != b"WEBP"
            or int.from_bytes(data[4:8], "little") != len(data) - 8
            or data[12:16] not in (b"VP8 ", b"VP8L", b"VP8X")):
        return False
    pos, has_image = 12, False
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        frame = pos + 8
        # Check framing and frame signatures without requiring a pixel decoder.
        has_image |= ((kind == b"VP8 " and size > 10 and data[frame + 3:frame + 6] == b"\x9d\x01\x2a")
                      or (kind == b"VP8L" and size > 5 and data[frame:frame + 1] == b"\x2f")
                      or (kind == b"ANMF" and size > 29))
        pos = frame + size + (size & 1)
    return pos == len(data) and has_image


def _exists(target: Path) -> bool:
    try:
        info = target.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"not a regular file: {target}")
    return True


def _save_new(target: Path, data: bytes) -> bool:
    temp = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".hvv-art-", delete=False) as file:
            temp = Path(file.name)
            file.write(data)
        try:
            # Expose only the complete file, without overwriting even if another process wrote it first.
            if os.name == "nt":
                temp.rename(target)  # Windows rename fails if the destination already exists.
            else:
                os.link(temp, target)
        except FileExistsError:
            if not _exists(target):
                raise
            return False
        return True
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _download(output: Path, cards: Iterable[tuple[int, bool]], opener: OpenerDirector) -> int:
    downloaded = existing = missing = optional_missing = 0
    next_request = 0.0
    for card_id, include_variant in cards:
        for variant in (("cards", "ur-bgm") if include_variant else ("cards",)):
            relative = f"{variant}/{card_id}.webp"
            target = output / relative
            if _exists(target):
                existing += 1
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            wait = next_request - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            request = Request(f"{_ART_BASE}/{relative}", headers={
                "Accept": "image/webp",
                "User-Agent": "nonebot-plugin-hvv-acgn (+https://github.com/Dragon-ts/nonebot-plugin-hvv-acgn)",
            })
            next_request = time.monotonic() + _MIN_INTERVAL
            try:
                with opener.open(request, timeout=_TIMEOUT) as response:
                    if response.status != 200:
                        raise ValueError(f"unexpected HTTP {response.status}: {relative}")
                    announced = response.headers.get("Content-Length")
                    length = int(announced) if announced is not None else None
                    if length is not None and not 0 < length <= _MAX_BYTES:
                        raise ValueError(f"invalid, incomplete or oversized WebP: {relative}")
                    data = response.read(_MAX_BYTES + 1)
            except HTTPError as exc:
                exc.close()
                if exc.code not in (404, 410):
                    raise
                if variant == "cards":
                    missing += 1
                    print(f"Not found: {relative}", flush=True)
                else:
                    optional_missing += 1
                continue
            if (length is not None and len(data) != length) or not _valid_webp(data):
                raise ValueError(f"invalid, incomplete or oversized WebP: {relative}")
            if _save_new(target, data):
                downloaded += 1
                print(f"Downloaded: {relative}", flush=True)
            else:
                existing += 1
    print(f"Downloaded {downloaded}; already present {existing}; missing {missing}; "
          f"optional UR variants absent {optional_missing}. Output: {output}")
    return int(missing > 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download selected public mirror illustrations for local use.")
    parser.add_argument("ids", type=_positive_int, nargs="*", metavar="ID", help="character IDs")
    parser.add_argument("--output", type=Path, default=Path("data/hvv_acgn/assets"), help="artwork directory")
    parser.add_argument("--catalog", type=Path, help="select cards from a local JSON or SQLite catalog")
    parser.add_argument("--tier", choices=TIERS, help="restrict catalog selection to one rarity tier")
    parser.add_argument("--limit", type=_positive_int, help=f"maximum catalog cards (default: {_DEFAULT_LIMIT})")
    parser.add_argument("--source-tiers", action="store_true", help="use the catalog's original rarity tiers")
    parser.add_argument("--ur-bgm", action="store_true", help="also try the alternate UR art for selected URs or IDs")
    args = parser.parse_intermixed_args(argv)
    if bool(args.ids) == bool(args.catalog):
        parser.error("provide character IDs or --catalog, not both")
    if args.catalog is None and (args.tier or args.limit is not None or args.source_tiers):
        parser.error("--tier, --limit and --source-tiers require --catalog")

    try:
        if args.catalog is None:
            cards = [(card_id, args.ur_bgm) for card_id in dict.fromkeys(args.ids)]
        else:
            pool = load_catalog(args.catalog, strict_tiers=not args.source_tiers)
            limit = min(len(pool), args.limit or _DEFAULT_LIMIT)
            # Finish reading the catalog and close its cursor before waiting on HTTP.
            with ExitStack() as scope:
                rows = iter(pool)
                if isinstance(rows, Generator):
                    scope.callback(rows.close)
                selected = (card for card in rows if args.tier is None or card.tier == args.tier)
                cards = [(card.id, args.ur_bgm and card.tier == "UR") for card in islice(selected, limit)]
            if not cards:
                raise ValueError("no cards selected")
        return _download(args.output, cards, build_opener(_NoRedirect()))
    except (OSError, ValueError, HTTPException) as exc:
        parser.exit(1, f"Download stopped: {exc}\nFiles already saved are kept; rerun to skip them.\n")
    except KeyboardInterrupt:
        parser.exit(130, "\nDownload interrupted. Files already saved are kept.\n")


if __name__ == "__main__":
    raise SystemExit(main())
