"""Card pools, card naming, exclusions and draw helpers for kira_card_draw.

Pure standard library. A pool is a folder of image files; each image is one
card. The card name is the file stem without a leading ``digits_`` sort prefix.
All pools are ordered by natural filename sort.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

IMAGE_EXTS: tuple[str, ...] = (".webp", ".png", ".jpg", ".jpeg")
BUILTIN_POOL_NAMES: tuple[str, ...] = ("mi_poker", "poker", "tarot")
SORT_PREFIX_RE = re.compile(r"^\d+_")
_NATURAL_RE = re.compile(r"(\d+)")
_RANGE_RE = re.compile(r"^\s*(\d+)\s*[-~–—～]\s*(\d+)\s*$")
_SINGLE_INDEX_RE = re.compile(r"^\s*(\d+)\s*$")
_SPEC_SPLIT_RE = re.compile(r"[,，、;；\r\n]+")

_RNG = secrets.SystemRandom()


class DrawError(ValueError):
    """Invalid draw/list request."""


@dataclass(frozen=True)
class Card:
    pool: str
    name: str
    stem: str
    path: Path


@dataclass
class Pool:
    name: str
    builtin: bool
    folder: Path
    cards: list[Card] = field(default_factory=list)


@dataclass
class PoolRegistry:
    pools: dict[str, Pool]
    default_pool: str | None
    all_names: list[str]


def strip_sort_prefix(stem: str) -> str:
    """Strip only a leading ``digits_`` sort prefix (e.g. ``01_黑桃A``)."""
    return SORT_PREFIX_RE.sub("", stem, count=1)


def strip_extension(token: str) -> str:
    """Strip one known image extension, case-insensitively."""
    lowered = token.lower()
    for ext in IMAGE_EXTS:
        if lowered.endswith(ext):
            return token[: -len(ext)]
    return token


def natural_key(text: str) -> tuple:
    """Case-insensitive natural sort key: 2 < 10, 01 and 1 compare numerically."""
    parts = _NATURAL_RE.split(text.casefold())
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part) for part in parts if part != ""
    )


def _is_safe_file(path: Path, root: Path) -> bool:
    try:
        if not path.is_file():
            return False
        if path.is_symlink():
            resolved = path.resolve()
            return resolved.is_relative_to(root.resolve())
        return True
    except OSError:
        return False


def scan_pool(
    name: str,
    folder: Path,
    *,
    builtin: bool = False,
    warn: Callable[[str], None] | None = None,
) -> Pool | None:
    """Scan one pool folder (top level only) and build its card list."""
    try:
        if not folder.is_dir():
            return None
        entries = sorted(
            (
                p
                for p in folder.iterdir()
                if not p.name.startswith(".")
                and p.suffix.lower() in IMAGE_EXTS
                and _is_safe_file(p, folder)
            ),
            key=lambda p: (natural_key(p.name), p.name.casefold()),
        )
    except OSError as exc:
        if warn:
            warn(f"无法读取牌池文件夹 {folder}: {exc}")
        return None

    cards: list[Card] = []
    seen: dict[str, str] = {}
    for path in entries:
        card_name = strip_sort_prefix(path.stem).strip()
        if not card_name:
            if warn:
                warn(f"跳过空卡名文件: {path.name}")
            continue
        if card_name in seen:
            if warn:
                warn(
                    f"牌池 {name} 中 {seen[card_name]} 与 {path.name} 卡名相同"
                    f"（{card_name}），已忽略后者"
                )
            continue
        seen[card_name] = path.name
        cards.append(Card(pool=name, name=card_name, stem=path.stem, path=path))
    return Pool(name=name, builtin=builtin, folder=folder, cards=cards)


def _normalize_entries(
    raw: object, field_name: str, warn: Callable[[str], None] | None
) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        if warn:
            warn(f"{field_name} 应为列表，实际为 {type(raw).__name__}，已忽略")
        return []
    entries: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            if warn:
                warn(f"{field_name} 中的项应为字符串，已忽略 {item!r}")
            continue
        text = item.strip()
        if text:
            entries.append(text)
    return entries


def _find_pool_name(discovered: dict[str, Pool], raw: str) -> str | None:
    if raw in discovered:
        return raw
    folded = raw.casefold()
    for name in discovered:
        if name.casefold() == folded:
            return name
    return None


def build_registry(
    presets_dir: Path,
    custom_root: Path,
    enabled_raw: object,
    blacklist_raw: object,
    *,
    warn: Callable[[str], None] | None = None,
) -> PoolRegistry:
    """Discover pools, apply enabled/blacklist rules and return enabled pools."""
    discovered: dict[str, Pool] = {}

    for name in BUILTIN_POOL_NAMES:
        pool = scan_pool(name, presets_dir / name, builtin=True, warn=warn)
        if pool is None:
            if warn:
                warn(f"缺少内置牌池文件夹: {presets_dir / name}")
            continue
        if not pool.cards:
            if warn:
                warn(f"内置牌池 {name} 没有可用图片，已跳过")
            continue
        discovered[name] = pool

    try:
        custom_dirs = (
            sorted(
                (p for p in custom_root.iterdir() if p.is_dir()),
                key=lambda p: (natural_key(p.name), p.name.casefold()),
            )
            if custom_root.is_dir()
            else []
        )
    except OSError as exc:
        if warn:
            warn(f"无法读取自定义牌池目录 {custom_root}: {exc}")
        custom_dirs = []

    for folder in custom_dirs:
        if folder.name.startswith("."):
            continue
        if folder.name.casefold() in {n.casefold() for n in BUILTIN_POOL_NAMES}:
            if warn:
                warn(f"自定义牌池名 {folder.name!r} 与内置牌池重名，已忽略")
            continue
        try:
            if folder.is_symlink() and not folder.resolve().is_relative_to(
                custom_root.resolve()
            ):
                if warn:
                    warn(f"跳过指向牌池目录外的符号链接: {folder}")
                continue
        except OSError:
            continue
        pool = scan_pool(folder.name, folder, builtin=False, warn=warn)
        if pool is None:
            continue
        if not pool.cards:
            if warn:
                warn(f"自定义牌池 {folder.name} 为空，已跳过")
            continue
        discovered[folder.name] = pool

    enabled_entries = _normalize_entries(enabled_raw, "enabled_pools", warn)
    blacklist_entries = _normalize_entries(blacklist_raw, "blacklist_pools", warn)

    blacklist: set[str] = set()
    for entry in blacklist_entries:
        canonical = _find_pool_name(discovered, entry)
        if canonical is None:
            if warn:
                warn(f"blacklist_pools 中的牌池不存在: {entry}")
            continue
        blacklist.add(canonical)

    all_names = list(discovered.keys())
    if len(enabled_entries) <= 1:
        enabled_names = [n for n in all_names if n not in blacklist]
    else:
        enabled_names = []
        for entry in enabled_entries:
            canonical = _find_pool_name(discovered, entry)
            if canonical is None:
                if warn:
                    warn(f"enabled_pools 中的牌池不存在: {entry}")
                continue
            if canonical in blacklist:
                if warn:
                    warn(
                        f"牌池 {canonical} 同时在 enabled_pools 和 blacklist_pools 中，已按黑名单禁用"
                    )
                continue
            if canonical not in enabled_names:
                enabled_names.append(canonical)

    default_pool: str | None = None
    if enabled_entries:
        first = _find_pool_name(discovered, enabled_entries[0])
        if first is not None and first in enabled_names:
            default_pool = first
        elif warn:
            warn(f"默认牌池不可用: {enabled_entries[0]}")

    return PoolRegistry(
        pools={name: discovered[name] for name in enabled_names},
        default_pool=default_pool,
        all_names=all_names,
    )


def parse_count(value: object) -> int:
    if value is None:
        return 1
    if isinstance(value, bool):
        raise DrawError("count 必须是整数")
    if isinstance(value, int):
        n = value
    elif (isinstance(value, float) and value.is_integer()) or (
        isinstance(value, str) and re.fullmatch(r"\s*[+-]?\d+\s*", value)
    ):
        n = int(value)
    else:
        raise DrawError(f"count 必须是整数，收到 {value!r}")
    if n < 1:
        raise DrawError(f"count 必须大于等于 1，收到 {n}")
    return n


def parse_bool(value: object, name: str, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in ("true", "1", "yes", "y", "是", "要"):
            return True
        if text in ("false", "0", "no", "n", "否", "不", ""):
            return False
    raise DrawError(f"{name} 必须是布尔值，收到 {value!r}")


def _split_spec(spec: str) -> list[str]:
    return [part.strip() for part in _SPEC_SPLIT_RE.split(spec) if part.strip()]


def _parse_range_token(token: str, total: int) -> list[int]:
    match = _RANGE_RE.match(token)
    if match:
        start, end = int(match.group(1)), int(match.group(2))
        if start > end:
            raise DrawError(f"范围 {token} 无效：起始序号不能大于结束序号")
        if start < 1 or end > total:
            raise DrawError(f"范围 {token} 超出 1-{total}")
        return list(range(start, end + 1))
    match = _SINGLE_INDEX_RE.match(token)
    if match:
        index = int(match.group(1))
        if index < 1 or index > total:
            raise DrawError(f"序号 {index} 超出 1-{total}")
        return [index]
    raise DrawError(f"无法识别的范围: {token}")


def parse_range_spec(spec: object, total: int) -> list[int]:
    """Parse a list-action range: all, 1-10, 7-8, 1,2,5 (mixed allowed)."""
    if spec is None:
        return list(range(1, total + 1))
    if not isinstance(spec, str):
        raise DrawError(f"range 必须是字符串，收到 {spec!r}")
    text = spec.strip()
    if not text or text.casefold() in ("all", "全部", "所有"):
        return list(range(1, total + 1))
    indices: list[int] = []
    seen: set[int] = set()
    for token in _split_spec(text):
        for index in _parse_range_token(token, total):
            if index not in seen:
                seen.add(index)
                indices.append(index)
    if not indices:
        raise DrawError("range 为空")
    return indices


def _match_card(pool: Pool, token: str) -> Card | None:
    token = token.strip()
    candidates = {token, strip_extension(token).strip()}
    for card in pool.cards:
        if card.name in candidates or card.stem in candidates:
            return card
    return None


def parse_card_spec(spec: object, pool: Pool) -> list[Card]:
    """Parse draw-action specific cards: indexes/ranges/names, mixed allowed."""
    if not isinstance(spec, str) or not spec.strip():
        raise DrawError("cards 必须是非空字符串")
    total = len(pool.cards)
    picked: list[Card] = []
    seen: set[tuple[str, str]] = set()

    def add(card: Card) -> None:
        key = (card.pool, card.name)
        if key not in seen:
            seen.add(key)
            picked.append(card)

    for token in _split_spec(spec):
        if _RANGE_RE.match(token) or _SINGLE_INDEX_RE.match(token):
            for index in _parse_range_token(token, total):
                add(pool.cards[index - 1])
            continue
        card = _match_card(pool, token)
        if card is None:
            raise DrawError(f"牌池 {pool.name} 中找不到卡: {token}")
        add(card)
    if not picked:
        raise DrawError("cards 为空")
    return picked


def parse_exclusions(
    entries: Iterable[str],
    registry: PoolRegistry,
    *,
    warn: Callable[[str], None] | None = None,
) -> set[tuple[str, str]]:
    """Parse excluded_cards/exclude entries into (pool, card_name) keys."""
    excluded: set[tuple[str, str]] = set()
    for raw in entries:
        if not isinstance(raw, str):
            continue
        entry = raw.strip()
        if not entry:
            continue
        if "/" in entry:
            pool_part, card_part = entry.split("/", 1)
            pool_part = pool_part.strip()
            card_part = card_part.strip()
            pool = _find_pool_name(registry.pools, pool_part)
            if pool is None:
                if warn:
                    warn(f"未找到排除项所在牌池: {entry}")
                continue
            targets = [registry.pools[pool]]
        else:
            card_part = entry
            targets = list(registry.pools.values())

        card_part = card_part.strip()
        card_name = card_part
        candidates = {card_name, strip_extension(card_name).strip()}
        matched = False
        for pool in targets:
            for card in pool.cards:
                if card.name in candidates or card.stem in candidates:
                    excluded.add((pool.name, card.name))
                    matched = True
        if not matched and warn:
            warn(f"未找到排除项: {entry}")
    return excluded


def filter_cards(pool: Pool, excluded: set[tuple[str, str]]) -> list[Card]:
    return [c for c in pool.cards if (pool.name, c.name) not in excluded]


def draw_random(cards: list[Card], count: int) -> list[Card]:
    if count > len(cards):
        raise DrawError(f"请求抽 {count} 张，但可抽的牌只有 {len(cards)} 张")
    return _RNG.sample(cards, count)


def scan_card_backs(
    roots: Iterable[Path],
    warn: Callable[[str], None] | None = None,
) -> dict[str, Path]:
    """Scan card back folders (later roots override earlier ones)."""
    found: dict[str, Path] = {}
    for root in roots:
        try:
            entries = sorted(
                (
                    p
                    for p in root.iterdir()
                    if not p.name.startswith(".")
                    and p.is_file()
                    and p.suffix.lower() in IMAGE_EXTS
                ),
                key=lambda p: (natural_key(p.name), p.name.casefold()),
            )
        except OSError:
            continue
        for path in entries:
            name = path.stem.strip()
            if not name:
                continue
            found[name] = path
    return found


def _find_back_name(backs: dict[str, Path], raw: str) -> str | None:
    if raw in backs:
        return raw
    folded = raw.casefold()
    for name in backs:
        if name.casefold() == folded:
            return name
    return None


def resolve_card_back(
    pool_name: str,
    entries: object,
    backs: dict[str, Path],
    *,
    default_back: str = "mi_poker",
    warn: Callable[[str], None] | None = None,
) -> Path | None:
    """Resolve the card back for one pool.

    Entries without ``/`` are global candidates. Entries with ``pool/back`` bind
    that pool to the named back(s); a bound pool uses only its own backs (random
    when several). A pool without a valid binding picks randomly from every back
    name configured in ``entries`` (global and bound names alike). If nothing is
    configured, fall back to ``default_back``.
    """
    if not backs:
        return None
    raw_entries = _normalize_entries(entries, "card_backs", warn)
    own: list[str] = []
    all_names: list[str] = []

    for raw in raw_entries:
        if "/" in raw:
            pool_part, back_part = raw.split("/", 1)
            pool_part = pool_part.strip()
            back_part = back_part.strip()
            canonical_back = _find_back_name(backs, back_part)
            if canonical_back is None:
                if warn:
                    warn(f"card_backs 中的卡背不存在: {raw}")
                continue
            if canonical_back not in all_names:
                all_names.append(canonical_back)
            if (
                _find_pool_name_for_back(pool_part, pool_name)
                and canonical_back not in own
            ):
                own.append(canonical_back)
        else:
            canonical_back = _find_back_name(backs, raw)
            if canonical_back is None:
                if warn:
                    warn(f"card_backs 中的卡背不存在: {raw}")
                continue
            if canonical_back not in all_names:
                all_names.append(canonical_back)

    if own:
        return backs[_RNG.choice(own)]
    if all_names:
        return backs[_RNG.choice(all_names)]
    fallback = _find_back_name(backs, default_back)
    if fallback is not None:
        return backs[fallback]
    if warn:
        warn("card_backs 没有可用卡背，且默认卡背 mi_poker 不存在")
    return None


def _find_pool_name_for_back(raw_pool: str, current_pool: str) -> str | None:
    """Match a configured pool name against the current pool (case-insensitive)."""
    if not raw_pool:
        return None
    if raw_pool == current_pool or raw_pool.casefold() == current_pool.casefold():
        return current_pool
    return None
