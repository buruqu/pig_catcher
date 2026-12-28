"""生日赠礼按角色、群、玩家和日期发放。调用方在同一事务登记 birthday_gifts。"""

from datetime import UTC, date, datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ...domain.birthdays import BIRTHDAYS
from ...domain.errors import FoodEffectError
from ...domain.food_templates import BIRTHDAY_DESCRIPTION, BIRTHDAY_EFFECT
from ..database import DatabaseSession
from .sp_desserts import issue_reward_food


@lru_cache(maxsize=80)
def _art_digest(identity: str) -> str:
    root = Path(__file__).resolve().parents[2] / "rendering" / "birthday_art"
    art = root / f"{identity}.png"
    if not art.is_file() or art.resolve() != art or art.parent != root:
        raise FoodEffectError("生日蛋糕立绘缺失，赠礼未发放。")
    return sha256(art.read_bytes()).hexdigest()


async def grant_birthday_food(
    session: DatabaseSession,
    *,
    scope_id: str,
    player_id: str,
    identity: str,
    pig_instance_id: str,
    event_date: str,
    now: str | datetime,
) -> dict:
    spec = BIRTHDAYS[identity]
    event = date.fromisoformat(event_date)
    if event.isoformat() != event_date or (event.month, event.day) != (spec.month, spec.day):
        raise FoodEffectError("生日蛋糕的角色与日期不符。")
    if isinstance(now, datetime):
        now = now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    previous = await session.fetch_one(
        """SELECT g.pig_instance_id, f.food_instance_id, f.short_code, f.display_name_snapshot AS name
             FROM birthday_gifts g JOIN food_instances f USING(food_instance_id)
            WHERE g.scope_id=? AND g.player_id=? AND g.event_date=? AND g.identity=?""",
        (scope_id, player_id, event_date, identity),
    )
    if previous:
        if previous["pig_instance_id"] != pig_instance_id:
            raise FoodEffectError("该角色本年度的生日赠礼已经领取。")
        return {**dict(previous), "event_date": event_date}
    source = await session.fetch_one(
        """SELECT t.catalog_hash, t.license FROM pig_instances p JOIN pig_templates t USING(template_id)
            WHERE p.pig_instance_id=? AND p.scope_id=? AND p.owner_player_id=? AND p.state='active'
              AND p.template_id=? AND p.display_name_snapshot=? AND t.enabled=1
              AND t.scope_type='common' AND t.consent_status='not-required'""",
        (pig_instance_id, scope_id, player_id, spec.template_id, spec.pig_name),
    )
    if not source:
        raise FoodEffectError("生日蛋糕与获赠成员或所属群不符。")
    gift = await issue_reward_food(
        session, scope_id=scope_id, player_id=player_id, pig_id=pig_instance_id, now=now,
        source={
            **dict(source), "image_relpath": f"birthday_art/{identity}.png", "image_sha256": _art_digest(identity),
        },
        template_id=spec.food_id, name=spec.food_name, description=BIRTHDAY_DESCRIPTION,
        effect_id=BIRTHDAY_EFFECT, params="{}", source_label="生日祭赠品", category="生日蛋糕",
        snapshot={"birthday": identity, "event_date": event_date, "source_id": pig_instance_id},
    )
    return {**gift, "event_date": event_date}
