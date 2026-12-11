"""Opt-in local artwork lookup and bounded on-demand image cache."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from nonebot import logger

from hvv_acgn_catalog import Card
from hvv_acgn_catalog.profile import CardProfile

_LAYOUT_VERSION = "hvv-0.3.0-1"
_MAX_ART_BYTES = 32 * 1024 * 1024
_MAX_IMAGE_BYTES = 2 * 1024 * 1024
_MAX_CACHE_FILES = 256
_CACHE_NAME = re.compile(r"card-[0-9a-f]{64}\.jpg")
Raster = Callable[[Card, CardProfile, Path, tuple[Path, Path]], bytes]


def _jpeg(data: bytes) -> bool:
    return (4 < len(data) <= _MAX_IMAGE_BYTES and data.startswith(b"\xff\xd8")
            and data.endswith(b"\xff\xd9"))


def _read_cached(path: Path) -> bytes | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            data = file.read(_MAX_IMAGE_BYTES + 1)
    except OSError:
        return None
    if not _jpeg(data):
        return None
    from PIL import Image

    try:
        with Image.open(BytesIO(data), formats=("JPEG",)) as decoded:
            if decoded.width * decoded.height > 2_000_000:
                return None
            decoded.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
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
    def __init__(self, art_dir: Path, fonts: tuple[Path, Path], cache_dir: Path | None, raster: Raster) -> None:
        self.art_dir = art_dir
        self.fonts = fonts
        self.cache_dir = cache_dir
        self._raster = raster
        self._lock = threading.Lock()

    def render(self, card: Card, lookup: Callable[[Card], CardProfile]) -> bytes | None:
        if card.id <= 0:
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
            try:
                return self._render_cached(card, profile, image)
            except (OSError, ValueError) as exc:
                logger.warning("四万分之一：#{} 的一份立绘无法渲染 ({})", card.id, exc)
        return None

    def _render_cached(self, card: Card, profile: CardProfile, image: Path) -> bytes:
        # Serialize rasterization to bound peak temporary pixel memory, including concurrent identical draws.
        with self._lock:
            cached = None
            if self.cache_dir is not None:
                inputs = (_LAYOUT_VERSION, card, profile, _file_stamp(image), tuple(map(_file_stamp, self.fonts)))
                digest = hashlib.sha256(repr(inputs).encode("utf-8", errors="surrogatepass")).hexdigest()
                cached = self.cache_dir / f"card-{digest}.jpg"
                data = _read_cached(cached)
                if data is not None:
                    return data
            data = self._raster(card, profile, image, self.fonts)
            if not _jpeg(data):
                raise ValueError("Pillow did not produce a supported JPEG")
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


def create_image_service(art_dir: Path, font_path: Path | None, cache_dir: Path | None) -> CardImages | None:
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
    return CardImages(resolved, fonts, cache_dir, render_card)
