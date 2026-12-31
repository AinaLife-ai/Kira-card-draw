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


# ---------------------------------------------------------------------------
# Flip animation (GIF)
# ---------------------------------------------------------------------------

FLIP_BACK_HOLD = 0.4
FLIP_COLORS = 128
MAX_FLIP_CACHE_FILES = 8
FLIP_BG = (12, 8, 18)


def _flip_size(count: int) -> tuple[int, int]:
    if count <= 1:
        return 480, 672
    if count <= 3:
        return 300, 420
    if count <= 9:
        return 180, 252
    return 140, 196


def _flip_tile(path: Path, size: tuple[int, int], warn) -> Any:
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as raw:
            return ImageOps.fit(
                ImageOps.exif_transpose(raw).convert("RGB"), size, Image.LANCZOS
            )
    except Exception as exc:  # noqa: BLE001 - corrupt image fallback
        if warn:
            warn(f"无法读取翻牌卡图 {path.name}，已用占位图代替: {exc}")
        return Image.new("RGB", size, (235, 235, 235))


def _flip_scale_x(img, scale: float):
    from PIL import Image

    if scale >= 0.999:
        return img.copy()
    width = max(2, round(img.width * scale))
    resized = img.resize((width, img.height), Image.LANCZOS)
    canvas = Image.new("RGB", img.size, FLIP_BG)
    canvas.paste(resized, ((img.width - width) // 2, 0))
    return canvas


def _flip_frame(back, face, progress: float):
    import math

    scale = max(0.02, abs(math.cos(math.pi * progress)))
    img = back if progress < 0.5 else face
    return _flip_scale_x(img, scale)


def _flip_key(
    cards: list, back_path: Path, size, cols, flip_time, face_time, frames
) -> str:
    parts = [f"v2|{size}|cols{cols}|ft{flip_time:.2f}|fd{face_time:.2f}|n{frames}"]
    parts.append(_stat_stamp(back_path))
    parts.extend(_stat_stamp(c.path) for c in cards)
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:20]


def _prune_flip_cache(cache_dir: Path, keep: Path) -> None:
    try:
        files = [p for p in cache_dir.glob("flip_*.gif") if p != keep and p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime_ns)
    except OSError:
        return
    overflow = len(files) + 1 - MAX_FLIP_CACHE_FILES
    cutoff = time.time_ns() - 60_000_000_000
    for path in files[: max(0, overflow)]:
        with contextlib.suppress(OSError):
            if path.stat().st_mtime_ns < cutoff:
                path.unlink()


def compose_flip_gif(
    cards: list,
    back_path: Path,
    cache_dir: Path,
    *,
    flip_time: float = 0.8,
    face_display_time: float = 5.5,
    warn: Callable[[str], None] | None = None,
) -> Path:
    """Compose a back->face->hold->face->back GIF for one or more cards."""
    from PIL import Image

    if not cards:
        raise ValueError("cards 不能为空")
    flip_time = max(0.2, min(3.0, float(flip_time)))
    face_display_time = max(5.0, float(face_display_time))
    size = _flip_size(len(cards))
    cols = min(6, len(cards))
    rows = (len(cards) + cols - 1) // cols
    gap, margin = 12, 12
    width = margin * 2 + cols * size[0] + (cols - 1) * gap
    height = margin * 2 + rows * size[1] + (rows - 1) * gap
    flip_frames = 8 if len(cards) <= 3 else (6 if len(cards) <= 9 else 5)

    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _flip_key(
        cards, back_path, size, cols, flip_time, face_display_time, flip_frames
    )
    out = cache_dir / f"flip_{key}.gif"
    if out.is_file():
        try:
            if out.stat().st_size > 0:
                with contextlib.suppress(OSError):
                    out.touch()
                return out
        except OSError:
            pass

    back = _flip_tile(back_path, size, warn)
    faces = [_flip_tile(c.path, size, warn) for c in cards]

    if len(cards) == 1:
        face = faces[0]
        frames: list[Any] = []
        durations: list[int] = []
        frames.append(back.copy())
        durations.append(int(FLIP_BACK_HOLD * 1000))
        for i in range(flip_frames):
            progress = (i + 1) / flip_frames
            frames.append(_flip_frame(back, face, progress))
            durations.append(int(flip_time / flip_frames * 1000))
        frames.append(face.copy())
        durations.append(int(face_display_time * 1000))
        for i in range(flip_frames):
            progress = 1 - (i + 1) / flip_frames
            frames.append(_flip_frame(back, face, progress))
            durations.append(int(flip_time / flip_frames * 1000))
        frames.append(back.copy())
        durations.append(int(FLIP_BACK_HOLD * 1000))
    else:
        stagger = (
            min(0.28, max(0.08, flip_time * 0.35))
            if len(cards) <= 6
            else max(0.05, min(0.12, flip_time / len(cards)))
        )
        forward_total = flip_time + (len(cards) - 1) * stagger

        def render(t: float):
            base = Image.new("RGB", (width, height), FLIP_BG)
            for i, face in enumerate(faces):
                if t < FLIP_BACK_HOLD:
                    img, scale = back, 1.0
                elif t < FLIP_BACK_HOLD + forward_total:
                    local = t - FLIP_BACK_HOLD - i * stagger
                    if local <= 0:
                        img, scale = back, 1.0
                    elif local >= flip_time:
                        img, scale = face, 1.0
                    else:
                        p = local / flip_time
                        img = back if p < 0.5 else face
                        import math

                        scale = max(0.02, abs(math.cos(math.pi * p)))
                elif t < FLIP_BACK_HOLD + forward_total + face_display_time:
                    img, scale = face, 1.0
                elif (
                    t
                    < FLIP_BACK_HOLD + forward_total + face_display_time + forward_total
                ):
                    local = (
                        t
                        - (FLIP_BACK_HOLD + forward_total + face_display_time)
                        - (len(cards) - 1 - i) * stagger
                    )
                    if local <= 0:
                        img, scale = face, 1.0
                    elif local >= flip_time:
                        img, scale = back, 1.0
                    else:
                        p = 1 - local / flip_time
                        img = back if p < 0.5 else face
                        import math

                        scale = max(0.02, abs(math.cos(math.pi * p)))
                else:
                    img, scale = back, 1.0
                row, col = divmod(i, cols)
                x = margin + col * (size[0] + gap)
                y = margin + row * (size[1] + gap)
                base.paste(_flip_scale_x(img, scale), (x, y))
            return base

        frames = [render(0)]
        durations = [int(FLIP_BACK_HOLD * 1000)]
        step = flip_time / flip_frames
        t = FLIP_BACK_HOLD
        while t < FLIP_BACK_HOLD + forward_total - 1e-6:
            t += step
            frames.append(render(t))
            durations.append(int(step * 1000))
        frames.append(render(FLIP_BACK_HOLD + forward_total + 0.01))
        durations.append(int(face_display_time * 1000))
        t = FLIP_BACK_HOLD + forward_total + face_display_time
        while (
            t
            < FLIP_BACK_HOLD + forward_total + face_display_time + forward_total - 1e-6
        ):
            t += step
            frames.append(render(t))
            durations.append(int(step * 1000))
        frames.append(
            render(
                FLIP_BACK_HOLD
                + forward_total
                + face_display_time
                + forward_total
                + 0.01
            )
        )
        durations.append(int(FLIP_BACK_HOLD * 1000))

    sample = Image.new("RGB", (frames[0].width, frames[0].height * 2), FLIP_BG)
    sample.paste(frames[0], (0, 0))
    sample.paste(frames[len(frames) // 2], (0, frames[0].height))
    sample.thumbnail((512, 512), Image.LANCZOS)
    palette = sample.quantize(colors=FLIP_COLORS, method=Image.MEDIANCUT)
    pframes = [
        frame.quantize(palette=palette, dither=Image.FLOYDSTEINBERG) for frame in frames
    ]
    tmp = out.with_name(f"{out.stem}.{uuid.uuid4().hex}.tmp")
    try:
        pframes[0].save(
            tmp,
            format="GIF",
            save_all=True,
            append_images=pframes[1:],
            duration=durations,
            loop=0,
            optimize=False,
            disposal=2,
        )
        os.replace(tmp, out)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                tmp.unlink()
    _prune_flip_cache(cache_dir, out)
    return out
