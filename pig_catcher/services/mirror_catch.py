"""同一条普通抓猪回执上的额外奇镜判定与收藏。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from secrets import SystemRandom, randbelow

from ..domain.enums import Rarity
from ..domain.errors import DomainValidationError
from ..domain.gameplay import generate_pig_attributes
from ..domain.mini_mirror import ALICE_SERIES, ALICE_TEMPLATE_ID, shrink_pig
from ..domain.mirror_outfits import MIRROR_SETS
from ..domain.mirrors import CLUE_MIRRORS, MIRRORS, current_mirror, is_clock_minute, local_time, weather_label
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories import GameplayRepository
from ..version import RULESET_VERSION
from .mini_mirror import mini_status
from .mirror_clues import clue_status, record_draw

ART = Path(__file__).resolve().parents[1] / "rendering" / "mirror_art"


def mirror_art(template_id: str) -> Path | None:
    if not template_id.startswith("pig-mirror-"):
        return None
    key = template_id.removeprefix("pig-mirror-")
    if key not in MIRRORS:
        return None
    path = ART / f"{key}.png"
    return path if path.is_file() else None


def mirror_summary(draw: dict) -> str:
    spec = MIRRORS[draw["key"]]
    cost = f"{spec.clue} −1 · 剩余 {draw['left']} 件" if draw["used_clue"] else ""
    if not draw["won"]:
        return f"奇镜追踪 · {cost}" if cost else ""
    return (
        f"奇镜来客 · ★★★★★★ {spec.name}（已收藏） · 收藏号 {draw['edition_number']:08d}"
        + ("\n报时猪敲了敲怀表，「现在是 9：47！」" if spec.key == "clock" else "")
        + ("\n" + cost if cost else "")
        + f"\n/展示猪猪 {spec.name}#{draw['edition_number']:08d}"
        + (f"\n/佩戴成就 {spec.name} · /主题背景 舞台" if spec.key in MIRROR_SETS else "")
    )


async def mirror_template(
    session: DatabaseSession, *, key: str, now: str, template: dict, art: Path,
) -> dict:
    spec = MIRRORS[key]
    template_id = "pig-mirror-" + spec.key
    # 普通公共模板限定一至五星。独立的禁抽底版只提供外键与素材信息，实际实例为六星。
    # 不借用常驻猪模板，避免被计为某团成员、旧图鉴或指定配方的原料。
    await session.execute(
        """INSERT INTO pig_templates(
            template_id,catalog_hash,template_version,display_name,rarity,scope_type,description,
            image_relpath,image_sha256,image_fit,length_min,length_max,weight_min,weight_max,
            fat_profile,source_label,license,consent_status,enabled,created_at,updated_at,
            collection_name,character_name
        ) VALUES(?,?,1,?,5,'common',?,?,?,'contain',?,?,?,?,'balanced','mirror','original','not-required',0,?,?,?,?)
        ON CONFLICT(template_id) DO NOTHING""",
        (template_id, template["catalog_hash"], spec.name, spec.description, f"mirror_art/{spec.key}.png",
         sha256(art.read_bytes()).hexdigest(), template["length_min"], template["length_max"],
         template["weight_min"], template["weight_max"], now, now, "奇镜猪猪",
         "冰川日菜" if spec.key == "clock" else ""),
    )
    stored = await session.fetch_one(
        """SELECT * FROM pig_templates WHERE template_id=? AND scope_type='common'
           AND enabled=0 AND source_label='mirror' AND display_name=?""", (template_id, spec.name)
    )
    if not stored:
        raise DomainValidationError("奇镜猪的素材编号有冲突，本次未扣除抓猪次数或线索。")
    return dict(stored)


async def register_alice(
    session: DatabaseSession, *, scope_id: str, pig_instance_id: str, repository: GameplayRepository,
) -> int:
    """直接捕获、个人复制和水镜复制都按同一款式独立发号。"""
    edition = await repository.issue_edition(
        session, scope_id=scope_id, pig_instance_id=pig_instance_id, series=ALICE_SERIES
    )
    await session.execute("UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (pig_instance_id,))
    return edition


async def _award(
    session: DatabaseSession, *, scope_id: str, player_id: str, draw: dict, now: str,
    repository: GameplayRepository, new_id: Callable[[], str], new_code: Callable[[DatabaseSession], Awaitable[str]],
    template: dict, art: Path, mini: bool, admin_source: dict | None = None,
) -> None:
    spec = (MIRRORS if admin_source is not None else CLUE_MIRRORS)[draw["key"]]
    template_id = "pig-mirror-" + spec.key
    stored = await mirror_template(session, key=spec.key, now=now, template=template, art=art)
    rng = SystemRandom()
    rolls = tuple(rng.random() for _ in range(5))
    attrs = generate_pig_attributes(
        rarity=Rarity.SIX, length_min=stored["length_min"], length_max=stored["length_max"],
        weight_min=stored["weight_min"], weight_max=stored["weight_max"],
        fat_profile=stored["fat_profile"], random_values=rolls,
    )
    if mini:
        attrs = shrink_pig(attrs, Rarity.SIX)
    pig_id = new_id()
    draw.update(pig_instance_id=pig_id, short_code=await new_code(session))
    await repository.insert_pig_instance(
        session, values={
            "pig_instance_id": pig_id, "short_code": draw["short_code"],
            "scope_id": scope_id, "owner_player_id": player_id, "template_id": template_id,
            "template_version": int(stored["template_version"]), "rarity": int(Rarity.SIX),
            "display_name_snapshot": spec.name, "size_value": attrs.size_value,
            "size_percentile": attrs.size_percentile, "weight_value": attrs.weight_value,
            "weight_percentile": attrs.weight_percentile, "fat_ratio": attrs.fat_ratio,
            "official_value": attrs.official_value, "ruleset_version": RULESET_VERSION,
            "random_snapshot_json": repository.random_snapshot_json(
                {"attribute_rolls": rolls, "mini_mirror": mini,
                 **(admin_source if admin_source is not None else {"mirror_draw": draw})}
            ),
            "acquired_at": now, "updated_at": now,
        },
    )
    draw["edition_number"] = await repository.issue_edition(
        session, scope_id=scope_id, pig_instance_id=pig_id, series=f"mirror:{spec.key}"
    )
    await session.execute("UPDATE pig_instances SET is_favorite=1 WHERE pig_instance_id=?", (pig_id,))


async def settle_mirror(
    session: DatabaseSession, *, scope_id: str, player_id: str, receipt_key: str, now: datetime,
    timestamp: str, target: str, templates: Sequence[dict], repository: GameplayRepository,
    new_id: Callable[[], str], new_code: Callable[[DatabaseSession], Awaitable[str]], mini: bool = False,
) -> dict | None:
    """已通过普通抓猪门禁与消息去重。点名不满足条件时回滚本次完整事务。"""
    natural = current_mirror(scope_id, now)
    key = target or natural
    if not key:
        return None
    if key == "alice":
        raise DomainValidationError("爱丽丝猪只能在萝莉奇镜中随普通六星出现，请直接 /抓猪。")
    if key not in CLUE_MIRRORS:
        raise DomainValidationError("请用 /猪猪图鉴 奇镜 查看可追踪的猪猪。")
    if key == "clock" and not is_clock_minute(now):
        time = local_time(now)
        upcoming = "今天 09:47" if time.hour < 9 or (time.hour == 9 and time.minute < 47) else (
            "今天 21:47" if time.hour < 21 or (time.hour == 21 and time.minute < 47) else "明天 09:47"
        )
        raise DomainValidationError(f"报时猪只在 09:47 和 21:47 各出现一分钟。下次是{upcoming}，未扣次数和发条。")
    spec = MIRRORS[key]
    art = mirror_art("pig-mirror-" + key)
    base = next((t for t in templates if t["template_id"] == "pig-r1-basic" and t["scope_type"] == "common"), None)
    if not art or not base:
        if target:
            raise DomainValidationError("奇镜素材暂不可用，未扣次数和线索。")
        return None
    status = await clue_status(session, scope_id=scope_id, player_id=player_id, now=now)
    count = status["counts"][key]
    use = count > 0 and status["remaining"] > 0
    if target and not use:
        if not status["remaining"]:
            raise DomainValidationError("今天已用完 5 件奇镜线索，仍可正常 /抓猪 自然遇见。")
        raise DomainValidationError(f"缺少{spec.clue}，未扣次数。可发 /猪猪派遣 自动 {spec.route}，或正常 /抓猪。")
    rate = (15 if key == natural else 8) if use else 3
    roll = randbelow(10_000)
    draw = dict(key=key, rate_bps=rate, roll=roll, won=roll < rate, used_clue=use, left=count-int(use))
    if draw["won"]:
        if key == "clock":
            draw["first"] = not await session.fetch_one(
                "SELECT 1 FROM achievement_unlocks WHERE player_id=? AND achievement_id='mirror-clock'", (player_id,)
            )
        await _award(
            session, scope_id=scope_id, player_id=player_id, draw=draw, now=timestamp,
            repository=repository, new_id=new_id, new_code=new_code, template=base, art=art, mini=mini,
        )
    await record_draw(
        session, scope_id=scope_id, player_id=player_id, receipt_key=receipt_key, now=now,
        key=key, rate_bps=rate, roll=roll, used_clue=use, pig_instance_id=draw.get("pig_instance_id", ""),
    )
    return draw


async def mirror_catalog_rows(
    session: DatabaseSession, *, scope_id: str, player_id: str, now: datetime,
) -> tuple[list[dict], str]:
    wins = {r["mirror_key"]: dict(r) for r in await session.fetch_all(
        """WITH obtained(mirror_key, pig_instance_id, acquired) AS (
               SELECT mirror_key,pig_instance_id,granted_at FROM admin_mirror_grants
               WHERE scope_id=:scope AND player_id=:player
               UNION ALL
               SELECT g.mirror_key, g.pig_instance_id, e.created_at FROM asset_transfer_events e
               JOIN admin_mirror_grants g ON g.pig_instance_id=e.asset_instance_id AND g.scope_id=e.scope_id
               WHERE e.scope_id=:scope AND e.to_player_id=:player AND e.asset_kind='pig'
               UNION ALL
               SELECT mirror_key,pig_instance_id,drawn_at FROM mirror_draws
               WHERE scope_id=:scope AND player_id=:player AND pig_instance_id IS NOT NULL
               UNION ALL
               SELECT d.mirror_key, d.pig_instance_id, e.created_at FROM asset_transfer_events e
               JOIN mirror_draws d ON d.pig_instance_id=e.asset_instance_id AND d.scope_id=e.scope_id
               WHERE e.scope_id=:scope AND e.to_player_id=:player AND e.asset_kind='pig'
               UNION ALL
               SELECT 'alice',p.pig_instance_id,p.acquired_at FROM pig_instances p
               JOIN pig_editions ed USING(pig_instance_id)
               WHERE p.scope_id=:scope AND p.template_id=:alice AND ed.series=:series
                 AND json_extract(p.random_snapshot_json,'$.alice_receiver')=:player
               UNION ALL
               SELECT 'alice',e.asset_instance_id,e.created_at FROM asset_transfer_events e
               JOIN pig_editions ed ON ed.pig_instance_id=e.asset_instance_id AND ed.scope_id=e.scope_id
               WHERE e.scope_id=:scope AND e.to_player_id=:player AND e.asset_kind='pig' AND ed.series=:series
           )
           SELECT mirror_key,COUNT(DISTINCT o.pig_instance_id) AS hits,
                  MIN(acquired) AS first_time, MAX(acquired) AS last_time,
                  MAX(p.size_value) AS size, MAX(p.weight_value) AS weight
           FROM obtained o JOIN pig_instances p USING(pig_instance_id) GROUP BY mirror_key""",
        {"scope": scope_id, "player": player_id, "alice": ALICE_TEMPLATE_ID, "series": ALICE_SERIES},
    )}
    entries = []
    for index, (key, spec) in enumerate(MIRRORS.items(), 1):
        win = wins.get(key, {})
        entries.append(dict(
            template_id="pig-mirror-" + key, display_name=spec.name, rarity=6, description=spec.description,
            image_relpath=f"mirror_art/{key}.png" if win else "", image_fit="contain", media_format="PNG",
            is_animated=False, frame_count=1, scope_type="common", collection_id="mirror",
            collection_name="奇镜猪猪", collection_slot=index, collection_total=len(MIRRORS),
            character_name="冰川日菜" if key == "clock" else "", discovered=bool(win),
            acquired_count=win.get("hits", 0), first_acquired_at=win.get("first_time", ""),
            last_acquired_at=win.get("last_time", ""), best_size=win.get("size"), best_weight=win.get("weight"),
            display_tags_json="[]",
        ))
    status = await clue_status(session, scope_id=scope_id, player_id=player_id, now=now)
    counts = " · ".join(f"{spec.clue} {status['counts'][key]}" for key, spec in CLUE_MIRRORS.items())
    mini = await mini_status(session, scope_id, now)
    note = (
        f"{weather_label(scope_id, now)}　已收集 {len(wins)}/{len(entries)}\n"
        f"{mini.label}\n{counts}　今日还可用 {status['remaining']} 件"
    )
    return entries, note
