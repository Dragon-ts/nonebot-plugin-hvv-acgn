"""Opt-in local artwork lookup and bounded on-demand image cache."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import struct
import threading
from collections.abc import Callable
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from nonebot import logger

from hvv_acgn_catalog import Card
from hvv_acgn_catalog.profile import CardProfile
from hvv_acgn_catalog.summaries import LocalSummaries
from hvv_acgn_catalog.ur_layout import SIZE as _UR_SIZE

if TYPE_CHECKING:
    from .render_ur import URTemplate

_LAYOUT_VERSION = "hvv-0.3.4-1"
_MAX_ART_BYTES = 32 * 1024 * 1024
_MAX_IMAGE_BYTES = 2 * 1024 * 1024
_MAX_PNG_BYTES = 3 * 1024 * 1024
_MAX_CACHE_FILES = 256
_CACHE_NAME = re.compile(r"card-[0-9a-f]{64}\.(jpg|png)")
Raster = Callable[[Card, CardProfile, Path, tuple[Path, Path]], bytes]


def _jpeg(data: bytes) -> bool:
    return (4 < len(data) <= _MAX_IMAGE_BYTES and data.startswith(b"\xff\xd8")
            and data.endswith(b"\xff\xd9"))


def _png(data: bytes) -> bool:
    return (24 < len(data) <= _MAX_PNG_BYTES and data.startswith(b"\x89PNG\r\n\x1a\n")
            and data.endswith(b"IEND\xaeB`\x82"))


def _read_cached(path: Path) -> bytes | None:
    png = path.suffix == ".png"
    maximum = _MAX_PNG_BYTES if png else _MAX_IMAGE_BYTES
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            data = file.read(maximum + 1)
    except OSError:
        return None
    if not (_png(data) if png else _jpeg(data)):
        return None
    from PIL import Image

    try:
        formats = ("PNG" if png else "JPEG",)
        with Image.open(BytesIO(data), formats=formats) as decoded:
            if png:
                if decoded.size != _UR_SIZE:
                    return None
                decoded.verify()
            else:
                if decoded.width * decoded.height > 2_000_000:
                    return None
                decoded.load()
        if png:
            # verify() checks chunk CRCs; reopen to check that the pixels actually decode.
            with Image.open(BytesIO(data), formats=formats) as decoded:
                decoded.load()
    except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError):
        return None
    try:
        os.utime(path, None, follow_symlinks=False)
    except (OSError, NotImplementedError):
        pass
    return data


def _file_stamp(path: Path) -> tuple[str, int, int]:
    info = path.stat()
    return str(path.resolve()), info.st_mtime_ns, info.st_size


class CardImages:
    def __init__(self, art_dir: Path, fonts: tuple[Path, Path], cache_dir: Path | None, raster: Raster,
                 *, ur_template: URTemplate | None = None, ur_unavailable: bool = False,
                 summaries: LocalSummaries | None = None) -> None:
        self.art_dir = art_dir
        self.fonts = fonts
        self.cache_dir = cache_dir
        self._raster = raster
        self._ur_template = ur_template
        self._ur_unavailable = ur_unavailable
        self._summaries = summaries
        self._lock = threading.Lock()

    def render(self, card: Card, lookup: Callable[[Card], CardProfile]) -> bytes | None:
        if card.id <= 0 or (card.tier == "UR" and self._ur_unavailable):
            return None
        filename = f"{card.id}.webp"
        defaults = (self.art_dir / "cards" / filename, self.art_dir / filename)
        candidates = (self.art_dir / "ur-bgm" / filename, *defaults) if card.tier == "UR" else defaults
        profile = None
        for image in candidates:
            try:
                info = image.stat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.debug("四万分之一：立绘文件不可读 ({})", exc)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_ART_BYTES:
                continue
            if profile is None:
                profile = lookup(card)
                if self._summaries is not None and not (profile.wish.strip() or profile.summary):
                    if summary := self._summaries.get(card.id):
                        profile = replace(profile, summary=summary)
            try:
                return self._render_cached(card, profile, image)
            except (OSError, ValueError) as exc:
                logger.warning("四万分之一：#{} 的一份立绘无法渲染 ({})", card.id, exc)
        return None

    def _render_cached(self, card: Card, profile: CardProfile, image: Path) -> bytes:
        # Serialize rasterization to bound peak temporary pixel memory, including concurrent identical draws.
        with self._lock:
            template = self._ur_template if card.tier == "UR" else None
            cached = None
            if self.cache_dir is not None:
                inputs = (_LAYOUT_VERSION, card, profile, _file_stamp(image), tuple(map(_file_stamp, self.fonts)))
                if template is not None:
                    inputs += (template.cache_key,)
                digest = hashlib.sha256(repr(inputs).encode("utf-8", errors="surrogatepass")).hexdigest()
                cached = self.cache_dir / f"card-{digest}.{'png' if template is not None else 'jpg'}"
                data = _read_cached(cached)
                if data is not None:
                    return data
            if template is not None:
                data = template.render(card, profile, image)
                valid = _png(data)
            else:
                data = self._raster(card, profile, image, self.fonts)
                valid = _jpeg(data)
            if not valid:
                raise ValueError("Pillow did not produce a supported card image")
            if cached is not None:
                self._save_cache(cached, data)
            return data

    def _save_cache(self, target: Path, data: bytes) -> None:
        temp = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, prefix=".render-", delete=False) as file:
                temp = Path(file.name)
                file.write(data)
            temp.replace(target)
            self._prune(target.parent)
        except OSError as exc:
            # A read-only/unavailable cache must not prevent sending a successfully rendered image.
            logger.debug("四万分之一：卡图缓存不可写 ({})", exc)
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _prune(cache_dir: Path) -> None:
        files = []
        for candidate in cache_dir.iterdir():
            if not _CACHE_NAME.fullmatch(candidate.name):
                continue
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                files.append((info.st_mtime_ns, candidate))
        for _, path in sorted(files)[:max(0, len(files) - _MAX_CACHE_FILES)]:
            path.unlink(missing_ok=True)


def create_image_service(art_dir: Path, font_path: Path | None, cache_dir: Path | None,
                         *, ur_template_dir: Path | None = None, summary_dir: Path | None = None) -> CardImages | None:
    try:
        # Import only on opt-in; text deployments do not need Pillow or a CJK font.
        from .render_card import render_card, resolve_fonts

        resolved = art_dir.resolve()
        if not resolved.is_dir():
            raise FileNotFoundError(f"not an artwork directory: {resolved}")
        fonts = resolve_fonts(font_path)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        logger.warning("四万分之一：卡图未启用，将仅发送文字 ({})", exc)
        return None
    template = None
    if ur_template_dir is not None:
        try:
            from .render_ur import URTemplate

            template = URTemplate(ur_template_dir, fonts, custom_font=font_path is not None)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("四万分之一：UR 原型模板不可用，将仅发送 UR 文字 ({})", exc)
    return CardImages(resolved, fonts, cache_dir, render_card, ur_template=template,
                      ur_unavailable=ur_template_dir is not None and template is None,
                      summaries=LocalSummaries(summary_dir) if summary_dir is not None else None)
