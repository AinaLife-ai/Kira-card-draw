"""Card image grid composition with disk cache for kira_card_draw."""

from __future__ import annotations

import contextlib
import hashlib
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

TILE_W = 240
TILE_H = 336
COLS = 6
GAP = 12
MARGIN = 12
MAX_CARDS_PER_IMAGE = 60
MAX_CACHE_FILES = 16
LAYOUT_VERSION = 2


def _stat_stamp(path: Path) -> str:
    try:
        st = path.stat()
        return f"{path}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return f"{path}:missing"


def _cache_key(cards: list) -> str:
    stamps = "|".join(_stat_stamp(c.path) for c in cards)
    payload = (
        f"v{LAYOUT_VERSION}|{TILE_W}x{TILE_H}|cols{COLS}|gap{GAP}|margin{MARGIN}"
        f"|max{MAX_CARDS_PER_IMAGE}|{stamps}"
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def _placeholder() -> Any:
    from PIL import Image

    return Image.new("RGBA", (TILE_W, TILE_H), (235, 235, 235, 255))


def _load_tile(path: Path, warn: Callable[[str], None] | None) -> Any:
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as raw:
            im = ImageOps.exif_transpose(raw).convert("RGBA")
        fitted = ImageOps.contain(im, (TILE_W, TILE_H), Image.LANCZOS)
        canvas = Image.new("RGBA", (TILE_W, TILE_H), (255, 255, 255, 255))
        canvas.alpha_composite(
            fitted,
            ((TILE_W - fitted.width) // 2, (TILE_H - fitted.height) // 2),
        )
        fitted.close()
        im.close()
        return canvas
    except Exception as exc:  # noqa: BLE001 - corrupt images fall back to placeholder
        if warn:
            warn(f"无法读取卡图 {path.name}，已用占位图代替: {exc}")
        return _placeholder()


def _prune_cache(cache_dir: Path, keep: Path) -> None:
    try:
        files = [p for p in cache_dir.glob("draw_*.webp") if p != keep and p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime_ns)
    except OSError:
        return
    overflow = len(files) + 1 - MAX_CACHE_FILES
    cutoff = time.time_ns() - 60_000_000_000
    for path in files[: max(0, overflow)]:
        with contextlib.suppress(OSError):
            if path.stat().st_mtime_ns < cutoff:
                path.unlink()
    # Remove stale temp files left by a crashed process.
    try:
        for tmp in cache_dir.glob("draw_*.tmp"):
            with contextlib.suppress(OSError):
                if tmp.stat().st_mtime_ns < keep.stat().st_mtime_ns - 3600_000_000_000:
                    tmp.unlink()
    except OSError:
        pass


def compose_grid(
    cards: list,
    cache_dir: Path,
    warn: Callable[[str], None] | None = None,
) -> Path:
    """Compose up to MAX_CARDS_PER_IMAGE cards into one 6-column WebP grid."""
    from PIL import Image

    if not cards:
        raise ValueError("cards 不能为空")
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _cache_key(cards)
    out = cache_dir / f"draw_{key}.webp"
    if out.is_file():
        try:
            if out.stat().st_size > 0:
                with contextlib.suppress(OSError):
                    out.touch()
                return out
        except OSError:
            pass

    tiles: list[Image.Image] = []
    try:
        for card in cards:
            tiles.append(_load_tile(card.path, warn))

        cols = min(COLS, len(tiles))
        rows = (len(tiles) + cols - 1) // cols
        width = MARGIN * 2 + cols * TILE_W + (cols - 1) * GAP
        height = MARGIN * 2 + rows * TILE_H + (rows - 1) * GAP
        grid = Image.new("RGBA", (width, height), (255, 255, 255, 255))
        for index, tile in enumerate(tiles):
            row, col = divmod(index, cols)
            x = MARGIN + col * (TILE_W + GAP)
            y = MARGIN + row * (TILE_H + GAP)
            grid.alpha_composite(tile, (x, y))

        tmp = out.with_name(f"{out.stem}.{uuid.uuid4().hex}.tmp")
        try:
            grid.save(tmp, "WEBP", quality=88, method=4)
            os.replace(tmp, out)
        finally:
            grid.close()
            with contextlib.suppress(OSError):
                if tmp.exists():
                    tmp.unlink()
    finally:
        for tile in tiles:
            tile.close()

    _prune_cache(cache_dir, out)
    return out


def compose_images(
    cards: list,
    cache_dir: Path,
    warn: Callable[[str], None] | None = None,
) -> list[Path]:
    """Split cards into chunks of at most MAX_CARDS_PER_IMAGE and compose each."""
    chunks = [
        cards[i : i + MAX_CARDS_PER_IMAGE]
        for i in range(0, len(cards), MAX_CARDS_PER_IMAGE)
    ]
    return [compose_grid(chunk, cache_dir, warn) for chunk in chunks]
