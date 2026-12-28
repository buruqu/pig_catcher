"""限定苏打冻仅随直接抓获发放。调用方持有抓猪事务。"""

from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ...domain.collectible_food import ALICE_IMAGE
from ...domain.food_templates import ALICE_DESCRIPTION, ALICE_EFFECT
from ...domain.mini_mirror import ALICE_TEMPLATE_ID
from ...domain.mirrors import ALICE, ALICE_DISH, ALICE_FOOD_ID
from ...domain.models import CommandIdentity
from ..database import DatabaseSession
from .sp_desserts import issue_reward_food


@lru_cache(maxsize=1)
def _image_digest() -> str:
    root = Path(__file__).resolve().parents[2]
    return sha256((root / "rendering" / ALICE_IMAGE).read_bytes()).hexdigest()


async def grant_alice_dessert(
    session: DatabaseSession, identity: CommandIdentity, pig_instance_id: str, now: datetime,
) -> dict | None:
    if await session.fetch_one(
        "SELECT 1 FROM alice_dessert_grants WHERE pig_instance_id=?", (pig_instance_id,)
    ):
        return None
    source = await session.fetch_one(
        """SELECT t.catalog_hash,t.license FROM pig_instances p JOIN pig_templates t USING(template_id)
           WHERE p.pig_instance_id=? AND p.scope_id=? AND p.owner_player_id=?
           AND p.state='active' AND p.rarity=6 AND p.display_name_snapshot=? AND t.template_id=?
           AND t.scope_type='common' AND t.consent_status='not-required' AND t.enabled=0 AND t.source_label='mirror'
           AND json_type(p.random_snapshot_json,'$.alice_roll')='integer'
           AND json_extract(p.random_snapshot_json,'$.alice_roll') BETWEEN 0 AND 29
           AND json_extract(p.random_snapshot_json,'$.alice_rate_percent') IN (10,30)
           AND json_extract(p.random_snapshot_json,'$.alice_roll')
              < json_extract(p.random_snapshot_json,'$.alice_rate_percent')
           AND json_extract(p.random_snapshot_json,'$.alice_receiver')=p.owner_player_id
           AND json_type(p.random_snapshot_json,'$.duplicate_reward_granted') IS NULL""",
        (pig_instance_id, identity.scope.value, identity.player_id, ALICE.name, ALICE_TEMPLATE_ID),
    )
    if not source:
        return None
    timestamp = now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    gift = await issue_reward_food(
        session,
        player_id=identity.player_id, scope_id=identity.scope.value, pig_id=pig_instance_id, now=timestamp,
        source={**dict(source), "image_relpath": ALICE_IMAGE, "image_sha256": _image_digest()},
        template_id=ALICE_FOOD_ID, name=ALICE_DISH, description=ALICE_DESCRIPTION,
        effect_id=ALICE_EFFECT, params="{}", source_label="萝莉奇镜赠品", category="奇镜甜品",
        snapshot={"alice_dessert": True, "source_id": pig_instance_id},
    )
    await session.execute(
        """INSERT INTO alice_dessert_grants(pig_instance_id,scope_id,player_id,food_instance_id,granted_at)
           VALUES(?,?,?,?,?)""",
        (pig_instance_id, identity.scope.value, identity.player_id, gift["food_instance_id"], timestamp),
    )
    return gift
