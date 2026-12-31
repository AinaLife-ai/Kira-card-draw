import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image

import images
from cards import Card


def make_cards(tmp_path: Path, count: int, prefix: str = "c") -> list[Card]:
    folder = tmp_path / "cards"
    folder.mkdir(exist_ok=True)
    result = []
    for i in range(count):
        path = folder / f"{i:03d}_{prefix}{i}.png"
        Image.new("RGB", (100, 150), (30 + i % 200, 80, 120)).save(path)
        result.append(Card("pool", f"{prefix}{i}", path.stem, path))
    return result


def test_grid_dimensions(tmp_path):
    cards = make_cards(tmp_path, 60)
    cache = tmp_path / "cache"
    cases = {
        1: (264, 360),
        6: (1524, 360),
        7: (1524, 708),
        54: (1524, 3144),
        60: (1524, 3492),
    }
    for n, expected in cases.items():
        path = images.compose_grid(cards[:n], cache)
        with Image.open(path) as im:
            assert im.size == expected, (n, im.size, expected)


def test_compose_images_splits_over_60(tmp_path):
    cards = make_cards(tmp_path, 61)
    cache = tmp_path / "cache"
    paths = images.compose_images(cards, cache)
    assert len(paths) == 2
    with Image.open(paths[0]) as im:
        assert im.size == (1524, 3492)
    with Image.open(paths[1]) as im:
        assert im.size == (264, 360)


def test_missing_image_uses_placeholder(tmp_path):
    cards = make_cards(tmp_path, 1)
    missing = Card("pool", "missing", "missing", tmp_path / "nope.png")
    warnings = []
    path = images.compose_grid([cards[0], missing], tmp_path / "cache", warnings.append)
    assert path.is_file()
    assert warnings


def test_concurrent_same_cache_key(tmp_path):
    cards = make_cards(tmp_path, 3)
    cache = tmp_path / "cache"
    errors = []

    def run():
        try:
            for _ in range(5):
                images.compose_grid(cards, cache)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        run()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: worker(), range(8)))
    assert not errors
    assert len(list(cache.glob("draw_*.webp"))) == 1


def test_cache_prune_keeps_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "MAX_CACHE_FILES", 2)
    monkeypatch.setattr(images.time, "time_ns", lambda: 10**30)
    cards = make_cards(tmp_path, 6)
    cache = tmp_path / "cache"
    paths = []
    for i in range(4):
        p = images.compose_grid(cards[i : i + 1], cache)
        paths.append(p)
    remaining = list(cache.glob("draw_*.webp"))
    assert len(remaining) == 2
    assert paths[-1] in remaining


def test_cache_key_changes_with_file_content(tmp_path):
    cards = make_cards(tmp_path, 1)
    cache = tmp_path / "cache"
    p1 = images.compose_grid(cards, cache)
    Image.new("RGB", (100, 150), (1, 2, 3)).save(cards[0].path)
    p2 = images.compose_grid(cards, cache)
    assert p1 != p2


def test_flip_gif_single_timing_and_loop(tmp_path):
    cards = make_cards(tmp_path, 1)
    back = tmp_path / "back.png"
    Image.new("RGB", (100, 150), (20, 20, 20)).save(back)
    out = images.compose_flip_gif(
        cards, back, tmp_path / "cache", flip_time=0.8, face_display_time=5.5
    )
    with Image.open(out) as im:
        assert im.n_frames > 5
        assert im.info.get("loop") == 0
        durations = []
        for i in range(im.n_frames):
            im.seek(i)
            durations.append(im.info.get("duration", 0))
        assert max(durations) >= 5500
        assert sum(durations) >= 7000


def test_flip_gif_grid_and_cache(tmp_path):
    cards = make_cards(tmp_path, 3)
    back = tmp_path / "back.png"
    Image.new("RGB", (100, 150), (20, 20, 20)).save(back)
    cache = tmp_path / "cache"
    p1 = images.compose_flip_gif(
        cards, back, cache, flip_time=0.6, face_display_time=5.0
    )
    p2 = images.compose_flip_gif(
        cards, back, cache, flip_time=0.6, face_display_time=5.0
    )
    assert p1 == p2
    with Image.open(p1) as im:
        assert im.n_frames > 5
        assert im.info.get("loop") == 0


def test_flip_face_display_minimum(tmp_path):
    cards = make_cards(tmp_path, 1)
    back = tmp_path / "back.png"
    Image.new("RGB", (100, 150), (20, 20, 20)).save(back)
    out = images.compose_flip_gif(
        cards, back, tmp_path / "cache", flip_time=0.5, face_display_time=0.1
    )
    with Image.open(out) as im:
        durations = []
        for i in range(im.n_frames):
            im.seek(i)
            durations.append(im.info.get("duration", 0))
        assert max(durations) >= 5000
