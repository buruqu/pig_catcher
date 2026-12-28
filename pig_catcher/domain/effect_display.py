"""图卡和文字共用的效果摘要。完整结算列表始终保存在原始回执中。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

MIRROR_PREFIX = "流形水镜冻：为"


def probability_effects(entries: Sequence[str]) -> tuple[str, ...]:
    """复制在抓获后结算，不能把复制条数写成概率倍率。"""
    return tuple(e for e in entries if not e.startswith(MIRROR_PREFIX))


def display_effects(entries: Sequence[str], *, cooking: bool = False) -> tuple[str, ...]:
    """保持少量原文，过长时按出现顺序合并，并提供本人最近一次操作的完整明细。"""
    if not entries:
        return ()
    mirrors = sum(e.startswith(MIRROR_PREFIX) for e in entries)
    counts = Counter(probability_effects(entries) if mirrors > 1 else entries)
    rows: list[str] = []
    if mirrors > 1:
        rows.append(f"流形水镜冻：本次共复制了 {mirrors} 只猪猪，不影响抓猪概率")
    omitted = 0
    for text, count in counts.items():
        line = text if count == 1 else f"{text} ×{count}"
        if len(rows) >= 4 or sum(map(len, rows)) + len(line) > 250:
            omitted += count
        else:
            rows.append(line)
    if omitted or mirrors > 1 or any(n > 1 for n in counts.values()):
        prefix = f"另有 {omitted} 条。" if omitted else ""
        detail = "做菜加成" if cooking else "加成"
        rows.append(f"{prefix}明细见 /抓猪状态 {detail}")
    return tuple(rows)


def display_summary(stored: str, effects: Sequence[str], excluded: Sequence[str], *, cooking: bool = False) -> str:
    """已保存的待发文字只替换对应说明，保留当时金额、名称、概率和其余原文。"""
    applied = display_effects(effects, cooking=cooking)
    skipped = display_effects(excluded, cooking=cooking)
    if effects and applied != tuple(effects):
        stored = stored.replace("美食加成：" + "；".join(effects), "美食加成：" + "；".join(applied), 1)
    if excluded and skipped != tuple(excluded):
        stored = stored.replace("互斥未叠加：" + "；".join(excluded), "互斥未叠加：" + "；".join(skipped), 1)
    used = len(probability_effects(effects))
    if used != len(effects):
        old = f"、美食加成 ×{len(effects)}"
        stored = stored.replace(old, f"、美食加成 ×{used}" if used else "", 1)
    return stored


def detail_page(entries: Sequence[str], excluded: Sequence[str], *, cooking: bool, page: int) -> str:
    title = "做菜加成" if cooking else "加成"
    all_rows = [*entries, *(f"互斥未叠加：{line}" for line in excluded)]
    if not all_rows:
        return "最近一次做菜没有额外加成。" if cooking else "最近一次抓猪没有额外加成。"
    pages = (len(all_rows) + 5) // 6
    if not 1 <= page <= pages:
        return f"本次明细共 {pages} 页。"
    start = (page - 1) * 6
    lines = [f"【{'做菜' if cooking else '抓猪'}加成明细】{page}/{pages}"]
    lines.extend(f"{i}. {s}" for i, s in enumerate(all_rows[start : start + 6], start + 1))
    if page < pages:
        lines.append(f"下一页：/抓猪状态 {title} {page + 1}")
    return "\n".join(lines)
