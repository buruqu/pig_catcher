"""巡演 SP 为额外实例，绝不替换普通抽取、保底或其图鉴进度。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from secrets import SystemRandom

from ..domain.enums import Rarity
from ..domain.gameplay import generate_pig_attributes
from ..domain.mini_mirror import shrink_pig
from ..domain.sp_bands import SP_BANDS
from ..domain.tour_catalog import THEMES_BY_ID
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories import GameplayRepository
from ..infrastructure.repositories.sp_desserts import grant_dessert
from ..version import RULESET_VERSION
from .sp_tour import consume_sp_chance, sp_status


def _available(row: dict, root: Path | None) -> bool:
    if row.get("scope_type") != "common" or not row.get("image_relpath"):
        return False
    if root is None:
        return True
    try:
        path = (root / str(row["image_relpath"])).resolve()
        return path.is_relative_to(root) and path.is_file()
    except (OSError, ValueError, RuntimeError):
        return False


def sp_summary(draw: dict) -> str:
    spec = SP_BANDS[draw["band"]]
    birthday = "生日 " if draw.get("birthday_receipt_id") else ""
    if not draw["won"]:
        return f"{birthday}SP 邂逅 · {spec.theme}未现身，剩余 {draw['remaining']} 次"
    label = "首获 · 本团巡演粉丝和猪币永久 +10%" if draw["first"] else "再次相遇 · 巡演加成不叠加"
    edition = f" · 收藏号 {draw['edition_number']:08d}" if draw.get("edition_number") else f"#{draw['short_code']}"
    dessert = draw.get("dessert")
    gift = f"\n首获赠送藏品美食 ★★★★★★ {dessert['name']}#{dessert['short_code']}" if dessert else ""
    return (
        f"{birthday}额外获得 ★★★★★★ {spec.pig_name}{edition}（已收藏）"
        f" · {label}{gift}\n/佩戴成就 {spec.achievement} 可换上整套装扮"
    )


async def settle_sp_bonus(
    session: DatabaseSession,
    *,
    scope_id: str,
    player_id: str,
    receipt_key: str,
    now: str,
    templates: Sequence[dict],
    repository: GameplayRepository,
    new_id: Callable[[], str],
    new_code: Callable[[DatabaseSession], Awaitable[str]],
    data_dir: Path | None,
    mini: bool = False,
) -> dict | None:
    """仅在正常抓猪通过回执查重、完成普通结算后调用；由同一事务原子提交。"""
    head = await sp_status(session, scope_id=scope_id, player_id=player_id)
    spec = SP_BANDS.get(head["band"])
    if not spec:
        return None
    template = next((t for t in templates if t["template_id"] == spec.template_id), None)
    if not template or not _available(template, data_dir):
        return None
    draw = await consume_sp_chance(
        session, scope_id=scope_id, player_id=player_id, receipt_key=receipt_key, available_bands={spec.band}
    )
    if not draw or not draw["won"]:
        return draw
    await insert_sp_pig(
        session, scope_id=scope_id, player_id=player_id, now=now, template=template,
        draw=draw, repository=repository, new_id=new_id, new_code=new_code, mini=mini,
    )
    if draw["first"]:
        draw["dessert"] = await grant_dessert(
            session, scope_id=scope_id, player_id=player_id, band=spec.band, period="first",
            source_id=receipt_key, pig_id=draw["pig_instance_id"], now=now,
        )
    return draw


async def insert_sp_pig(
    session: DatabaseSession,
    *,
    scope_id: str,
    player_id: str,
    now: str,
    template: dict,
    draw: dict,
    repository: GameplayRepository,
    new_id: Callable[[], str],
    new_code: Callable[[DatabaseSession], Awaitable[str]],
    admin_source: dict | None = None,
    mini: bool = False,
) -> None:
    """共享六星属性、收藏和首获判定，不替管理员构造邂逅记录。"""
    spec = SP_BANDS[draw["band"]]
    rng = SystemRandom()
    rolls = tuple(rng.random() for _ in range(5))
    attrs = generate_pig_attributes(
        rarity=Rarity.SIX,
        length_min=float(template["length_min"]),
        length_max=float(template["length_max"]),
        weight_min=float(template["weight_min"]),
        weight_max=float(template["weight_max"]),
        fat_profile=str(template["fat_profile"]),
        random_values=rolls,
    )
    if mini:
        attrs = shrink_pig(attrs, Rarity.SIX)
    draw.update(pig_instance_id=new_id(), short_code=await new_code(session))
    await repository.insert_pig_instance(
        session,
        values={
            "pig_instance_id": draw["pig_instance_id"],
            "short_code": draw["short_code"],
            "scope_id": scope_id,
            "owner_player_id": player_id,
            "template_id": spec.template_id,
            "template_version": int(template["template_version"]),
            "rarity": int(Rarity.SIX),
            "display_name_snapshot": spec.pig_name,
            "size_value": attrs.size_value,
            "size_percentile": attrs.size_percentile,
            "weight_value": attrs.weight_value,
            "weight_percentile": attrs.weight_percentile,
            "fat_ratio": attrs.fat_ratio,
            "official_value": attrs.official_value,
            "ruleset_version": RULESET_VERSION,
            "random_snapshot_json": repository.random_snapshot_json(
                {
                    **(admin_source if admin_source is not None else {"sp_draw": draw}),
                    "attribute_rolls": rolls,
                    "mini_mirror": mini,
                }
            ),
            "acquired_at": now,
            "updated_at": now,
        },
    )
    draw["edition_number"] = await repository.issue_edition(
        session, scope_id=scope_id, pig_instance_id=draw["pig_instance_id"], series=f"sp:{spec.band}"
    )
    await session.execute(
        "UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (draw["pig_instance_id"],)
    )
    unlocked = await session.execute(
        """INSERT INTO sp_band_unlocks(scope_id,player_id,band,acquired_at) VALUES(?,?,?,?)
           ON CONFLICT(scope_id,player_id,band) DO NOTHING""",
        (scope_id, player_id, spec.band, now),
    )
    draw["first"] = unlocked.rowcount == 1


async def sp_catalog_rows(
    session: DatabaseSession, *, scope_id: str, player_id: str, templates: Sequence[dict], data_dir: Path | None
) -> tuple[list[dict], str]:
    """合并本人邂逅、生日机会与管理员发放，按获得来源累计。"""
    wins = {
        row["band"]: dict(row)
        for row in await session.fetch_all(
            """SELECT u.band,u.acquired_at,COUNT(d.receipt_key) + (
                   SELECT COUNT(*) FROM sp_admin_grants g
                   WHERE g.scope_id=u.scope_id AND g.player_id=u.player_id AND g.band=u.band
               ) + (
                   SELECT COUNT(*) FROM birthday_sp_draws hit JOIN birthday_sp_batches batch
                     ON batch.receipt_id=hit.batch_id AND hit.roll<batch.rate_bps
                   WHERE batch.scope_id=u.scope_id AND batch.player_id=u.player_id AND batch.band=u.band
               ) AS hits
               FROM sp_band_unlocks u
               LEFT JOIN sp_tour_batches b ON b.scope_id=u.scope_id AND b.player_id=u.player_id AND b.band=u.band
               LEFT JOIN sp_tour_draws d ON d.run_id=b.run_id AND d.roll<b.rate_bps
               WHERE u.scope_id=? AND u.player_id=? GROUP BY u.band,u.acquired_at""",
            (scope_id, player_id),
        )
    }
    sources = {t["template_id"]: t for t in templates}
    entries = []
    visible = set()
    for index, spec in enumerate(SP_BANDS.values(), 1):
        source = sources.get(spec.template_id)
        if not source or not _available(source, data_dir):
            continue
        visible.add(spec.band)
        win = wins.get(spec.band, {})
        entries.append(dict(
            source,
            display_name=spec.pig_name,
            rarity=6,
            image_relpath=source["image_relpath"] if win else "",
            collection_id="sp",
            collection_name=THEMES_BY_ID[spec.band].band_name,
            collection_slot=index,
            collection_total=len(SP_BANDS),
            discovered=bool(win),
            acquired_count=win.get("hits", 0),
            first_acquired_at=win.get("acquired_at", ""),
            last_acquired_at="",
            best_size=None,
            best_weight=None,
            display_tags_json='["巡演 +10%"]',
        ))
    state = await sp_status(session, scope_id=scope_id, player_id=player_id)
    if not state["remaining"]:
        note = "同团 3 位不同成员巡演三站，总评 A 及以上可获得 5 次 SP 邂逅机会"
    elif state["band"] not in visible:
        note = f"队首乐队素材暂不可用，已保留 {state['remaining']} 次机会"
    else:
        prefix = "生日优先 " if state.get("birthday_remaining") else "隐藏安可 " if state["encore"] else ""
        note = (
            f"下一团 {THEMES_BY_ID[state['band']].band_name} · "
            f"{prefix}{state['rate_bps']/100:g}% × {state['batch_remaining']} 次"
            f" · 共余 {state['remaining']} 次 · /抓猪"
        )
    if state.get("birthday_remaining"):
        note += f"\n生日余 {state['birthday_remaining']} 次 · 巡演余 {state['tour_remaining']} 次"
    return entries, note
