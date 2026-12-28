"""派遣只读投影与图片视图；结算由服务先在同一事务完成。"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from ..domain.dispatch import (
    DUPLICATE_SOUVENIR_COINS,
    MATERIAL_SCALE,
    MATERIALS,
    REGIONS,
    REGIONS_BY_ID,
    TOOLS,
    TOOLS_BY_ID,
    DispatchError,
    block_yield,
    option_coins,
    proficiency,
    safe_display_name,
    souvenir_id,
    team_slots,
    travel_coins,
)
from ..domain.dispatch_views import DispatchLine as Line
from ..domain.dispatch_views import DispatchPanel as Panel
from ..domain.dispatch_views import DispatchPigCard, DispatchView
from ..domain.mirrors import CLUE_CAP, CLUE_MIRRORS, MIRROR_BY_ROUTE
from ..domain.models import CommandIdentity
from ..infrastructure.database import DatabaseSession
from ..infrastructure.repositories.dispatch import DispatchRepository
from ..infrastructure.repositories.mirror_clues import clue_status

_CST = timezone(timedelta(hours=8))
_STATUS = {"traveling": "旅行中", "completed": "平安归来", "recalled": "已召回"}
_BONUS_NAMES = {
    "low_star_ppm": "全低星队",
    "tags_ppm": "区域特长",
    "attribute_ppm": "相对体型/重量",
    "proficiency_ppm": "旅行熟练度",
}


def local_time(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000, _CST).strftime("%m-%d %H:%M")


def units_text(units: int) -> str:
    whole, remainder = divmod(abs(units), MATERIAL_SCALE)
    tail = f".{remainder:07d}".rstrip("0") if remainder else ""
    return ("-" if units < 0 else "") + f"{whole}{tail}"


def pig_card(member: dict[str, Any], *, team_slot: int | None = None) -> DispatchPigCard:
    prefix = f"第{team_slot}队 · " if team_slot is not None else ""
    return DispatchPigCard(
        name=member["name"],
        short_code=member["short_code"],
        edition_code=member.get("edition_code", ""),
        rarity=member["rarity"],
        image_relpath=member["image_relpath"],
        tags=tuple(dict.fromkeys((*member["tags"], *member.get("display_tags", ())[:2]))),
        summary=f"{prefix}熟练度 Lv.{member['proficiency']} · 累计远行 {member['hours']}h",
        favorite=member["favorite"],
        template_id=member["template_id"],
    )


def reward_lines(rewards: list[dict[str, Any]]) -> tuple[Line, ...]:
    materials: dict[str, int] = {}
    coins: dict[str, int] = {}
    extras = []
    for reward in rewards:
        if "coins" in reward:
            label = reward["name"]
            coins[label] = coins.get(label, 0) + reward["coins"]
        elif "mirror_key" in reward:
            spec = CLUE_MIRRORS[reward["mirror_key"]]
            amount = reward["whole_delta"]
            tip = "已达库存上限" if amount < reward["offered"] else f"可助遇{spec.name} · /猪猪百科 {spec.name}"
            extras.append(Line(reward["name"], f"+{amount}", tip))
        elif "material_id" in reward:
            key = reward["material_id"]
            materials[key] = materials.get(key, 0) + reward["delta_units"]
        else:
            extras.append(Line(reward["name"], "+1", "纪念品" if "souvenir_id" in reward else "器具成品"))
    return (
        tuple(Line(label, f"+{amount} 猪币") for label, amount in coins.items())
        + tuple(
            Line(MATERIALS[key], ("+" if value >= 0 else "") + units_text(value), "历史收获")
            for key, value in materials.items()
            if value
        )
        + tuple(extras)
    )


def option_text(option: dict[str, Any], *, historical: bool = False) -> str:
    kind = option["kind"]
    coins = option_coins(option)
    if coins and not historical:
        return f"猪币 ×{coins}"
    if kind in ("materials", "notes"):
        return f"{MATERIALS[option['material_id']]} ×{option['quantity']}"
    if kind == "souvenir":
        note = "2补给" if historical else f"{DUPLICATE_SOUVENIR_COINS}猪币"
        return f"纪念品·{option['name']}（重复时转{note}）"
    if kind in ("recipe", "tool"):
        return f"旅行器具·{option['name']} ×1"
    return "一段属于这支队伍的旅行见闻"


class DispatchQueries:
    def __init__(self, repository: DispatchRepository) -> None:
        self.repo = repository

    @staticmethod
    def view(identity: CommandIdentity, title: str, **kwargs: Any) -> DispatchView:
        return DispatchView(
            title=title, player_name=safe_display_name(identity.display_name, identity.user_id), **kwargs
        )

    async def overview(self, session: DatabaseSession, identity: CommandIdentity, now_ms: int) -> DispatchView:
        profile = await self.repo.profile(session, identity.player_id)
        slots = team_slots(profile["effective_seconds"])
        active = {trip["slot"]: trip for trip in await self.repo.trips(session, identity.player_id, active=True)}
        teams = {
            row["slot"]: json.loads(row["member_ids_json"])
            for row in await session.fetch_all(
                "SELECT * FROM dispatch_teams WHERE player_id=? ORDER BY slot",
                (identity.player_id,),
            )
        }
        panels, cards = [], []
        for slot in range(1, slots + 1):
            trip = active.get(slot)
            if trip:
                snapshot = json.loads(trip["snapshot_json"])
                cards.extend(pig_card(member, team_slot=slot) for member in snapshot["members"])
                remaining = max(1, math.ceil((trip["ends_ms"] - now_ms) / 60_000))
                panels.append(
                    Panel(
                        f"第{slot}队 · {REGIONS_BY_ID[snapshot['region_id']].name}",
                        (
                            Line("队员", "、".join(member["name"] for member in snapshot["members"])),
                            Line(
                                "预计归来",
                                local_time(trip["ends_ms"]),
                                f"还需{remaining}分钟 · 已完成{trip['processed_blocks']}个4小时块",
                            ),
                        ),
                        f"旅行中 · 旅程 {trip['trip_id']}",
                    )
                )
            else:
                names = []
                for pig_id in teams.get(slot, []):
                    try:
                        member = await self.repo.member(session, identity.player_id, pig_id)
                        names.append(member["name"] + ("（其他队占用）" if member["busy_purpose"] else ""))
                    except DispatchError:
                        names.append("原队员已不在背包，请重新编队")
                panels.append(
                    Panel(
                        f"第{slot}队 · 待命",
                        (Line("队员", "、".join(names) or "尚未编队"),),
                        f"/猪猪派遣 {'出发' if names else '编队'} {slot} …",
                    )
                )
        unread = await session.fetch_one(
            "SELECT COUNT(*) FROM dispatch_trips WHERE player_id=? AND status!='traveling' AND viewed=0",
            (identity.player_id,),
        )
        pending = await session.fetch_one(
            "SELECT COUNT(*) FROM dispatch_choices WHERE player_id=? AND selected IS NULL",
            (identity.player_id,),
        )
        hours = profile["effective_seconds"] / 3600
        next_unlock = "队伍已全部解锁" if slots == 3 else f"累计{'12' if slots == 1 else '72'}小时解锁下一队"
        return self.view(
            identity,
            "猪猪远行社",
            stats=(
                Line("可用队伍", f"{slots}/3", next_unlock),
                Line("有效远行", f"{hours:.2f}h", "并行队伍不重复累计时间"),
                Line("返程 / 待选奇遇", f"{unread[0]} / {pending[0]}", "奖励已入账，未读记录不失效"),
            ),
            pigs=tuple(cards),
            panels=tuple(panels),
            hints=(
                *(("/猪猪派遣 自动 青草近郊　免费8小时，预览后发 /猪猪派遣 确认",) if len(active) < slots else ()),
                "/猪猪派遣 路线　/猪猪派遣 返程　/派遣背包　/派遣奇遇",
                "/猪猪派遣 帮助 查看完整可复制命令；所有时间为北京时间。",
            ),
        )

    def routes(self, identity: CommandIdentity) -> DispatchView:
        panels = tuple(
            Panel(
                region.name,
                (
                    Line("每4小时满编基础产出", f"{travel_coins(*block_yield(3, 0))} 猪币"),
                    *(
                        (Line("完整返程", f"每4小时带回 1 件{spec.clue}", f"帮助遇见{spec.name}"),)
                        if (spec := MIRROR_BY_ROUTE.get(region.name)) else ()
                    ),
                    Line("本区纪念品", "、".join(region.souvenirs)),
                    Line("出发费用", f"{region.fee} 猪币 / 4h", "确认时一次扣除；召回不退费"),
                    Line("区域特长", " / ".join(region.tags)),
                    Line(
                        "属性偏好",
                        ("重量较高" if region.attribute == "weight" else "体型较小") + "的本品种个体",
                        "比较各自品种区间，不比绝对体重或售价",
                    ),
                ),
            )
            for region in REGIONS
        )
        return self.view(
            identity,
            "五条路线 · 总有一处值得出发",
            panels=panels,
            banner="4 / 8 / 12 / 24小时｜1 / 2 / 3只队员对应40% / 70% / 100%产出",
            hints=(
                "全低星队+10%；命中特长最多+10%；属性最多+5%；熟练度最多+5%，加法合计上限30%。",
                "同玩家同区域共享奇遇积累：每完整探索单位10%概率，连续9次未遇则第10次必遇。",
                "/猪猪派遣 出发 1 青草近郊 4小时",
            ),
        )

    def team_preview(self, identity: CommandIdentity, slot: int, members: list[dict[str, Any]]) -> DispatchView:
        return self.view(
            identity,
            f"编队预览 · 第{slot}队",
            pigs=tuple(pig_card(m) for m in members),
            banner="将清空这支空闲队伍" if not members else "仅保存队伍，不扣猪币、不占用猪猪。",
            panels=(
                Panel(
                    "安全检查",
                    (
                        Line(
                            "队伍构成",
                            f"{len(members)}只",
                            "至少一只低星，最多一只高星" if members else "清空后可重新编队",
                        ),
                        Line("收藏保护", "保留收藏标记", "明确编号点名的收藏猪允许旅行；不会消耗猪猪"),
                    ),
                ),
            ),
            hints=("2分钟内 /猪猪派遣 确认；/猪猪派遣 取消 放弃。",),
        )

    def start_preview(
        self,
        identity: CommandIdentity,
        snapshot: dict[str, Any],
        now_ms: int,
        *,
        started: bool = False,
        trip_id: str = "",
        auto_choices: int = 0,
    ) -> DispatchView:
        region = REGIONS_BY_ID[snapshot["region_id"]]
        bonus = snapshot["bonus"]
        primary, supply = block_yield(len(snapshot["members"]), sum(bonus.values()))
        blocks = snapshot["hours"] // 4
        rows = [
            Line("预计返程奖励", f"{travel_coins(primary * blocks, supply * blocks)} 猪币", "含队伍加成，不含奇遇"),
            Line("猪币费用", str(snapshot["fee"]), "已扣除" if started else "确认后扣除"),
            Line("本区纪念品", "、".join(region.souvenirs), "遇到奇遇时有机会带回"),
            Line(
                "器具",
                TOOLS_BY_ID[snapshot["tool_id"]].name if snapshot["tool_id"] else "无",
                "出发时消耗1件，召回不退" if snapshot["tool_id"] else "每次最多携带1件",
            ),
        ]
        if spec := MIRROR_BY_ROUTE.get(region.name):
            rows.append(Line("奇镜线索", f"{spec.clue} ×{blocks}", f"完整返程带回，最多存 {CLUE_CAP} 件"))
        if snapshot["tool_id"]:
            options = snapshot["tool_options"]
            text = TOOLS_BY_ID[snapshot["tool_id"]].summary
            if "preference" in options:
                text += f" 默认选择{options['preference']}。"
            rows.append(Line("器具设置", text))
        from ..infrastructure.repositories.achievement_coupons import AchievementCouponRepository

        rows.append(
            Line(
                "成就券",
                AchievementCouponRepository.description(snapshot.get("coupons", {})),
                "路费/行李占同一数值槽；惊喜券独立。免费路线不消耗路费券，提前召回不返已用券。",
            )
        )
        for usage in snapshot.get("coupon_uses", []):
            benefit = {
                "dispatch-bill": f"本次旅费减免{usage.get('coin_saving', 0)}猪币",
                "dispatch-luggage": "正常返程加赠一张旅行纪念卡",
                "dispatch-story": "正常返程加赠一段旅行故事",
            }.get(usage["ticket_id"], "")
            rows.append(Line(usage["name"], f"剩余{usage['remaining']}张", benefit))
        panels = (
            Panel("出发快照 · 基础预期，不含奇遇", tuple(rows), "返程时按完整4小时块合计，不足1猪币的部分舍去。"),
            Panel("产出加成", tuple(Line(_BONUS_NAMES[key], f"+{value / 10_000:g}%") for key, value in bonus.items())),
        )
        hints = (
            (f"/派遣游记 {trip_id} 查看旅行；/猪猪派遣 召回 {snapshot['slot']} 可提前返回。",)
            if started
            else (
                "2分钟内 /猪猪派遣 确认 后出发；/猪猪派遣 取消 放弃。",
                "确认时再次校验所有权、收藏、交易锁、占用、余额和器具库存。",
            )
        )
        if auto_choices:
            hints += (f"已按预设处理{auto_choices}条上次遗留奇遇，可在 /派遣游记 查看。",)
        return self.view(
            identity,
            f"{'出发啦' if started else '出发预览'} · 第{snapshot['slot']}队",
            scene_key=region.region_id,
            panels=panels,
            pigs=tuple(pig_card(m) for m in snapshot["members"]),
            stats=(
                Line("目的地", region.name),
                Line("旅行时长", f"{snapshot['hours']}h"),
                Line("预计归来", local_time(now_ms + snapshot["hours"] * 3600_000)),
            ),
            banner="猪猪已进入旅行保护，不占抓猪额度，不触发或消耗抓猪/做菜效果。"
            if started
            else "不会消耗猪猪；确认后旅行期间无法做菜、售卖、赠送、交易或参加其他活动。",
            hints=hints,
        )

    async def bag(self, session: DatabaseSession, identity: CommandIdentity, now_ms: int) -> DispatchView:
        clues = await clue_status(
            session, scope_id=identity.scope.value, player_id=identity.player_id,
            now=datetime.fromtimestamp(now_ms / 1000, _CST),
        )
        tools = {
            row["tool_id"]: row["quantity"]
            for row in await session.fetch_all(
                "SELECT * FROM dispatch_tools WHERE player_id=?",
                (identity.player_id,),
            )
        }
        count = await session.fetch_one(
            "SELECT COUNT(*) FROM dispatch_souvenirs WHERE player_id=?", (identity.player_id,)
        )
        return self.view(
            identity,
            "派遣背包",
            panels=(
                Panel(
                    f"奇镜线索 · 今日还可用 {clues['remaining']} 件",
                    tuple(
                        Line(spec.clue, f"{clues['counts'][spec.key]}/{CLUE_CAP}", f"{spec.route} · {spec.name}")
                        for spec in CLUE_MIRRORS.values()
                    ),
                    "完整返程每 4 小时带回 1 件。天气或时间吻合时抓猪自动用 1 件。",
                ),
                Panel(
                    "旅行器具",
                    tuple(Line(tool.name, f"{tools.get(tool.tool_id, 0)}件", tool.summary) for tool in TOOLS),
                ),
            ),
            stats=(Line("自然纪念品", f"{count[0]}/20", f"重复纪念品自动变成{DUPLICATE_SOUVENIR_COINS}猪币"),),
            hints=(
                "/猪猪图鉴 奇镜　/猪猪商城 派遣　/派遣游记 纪念品",
                "/猪币账本 查看旅行收支。",
            ),
        )

    def recipes(self, identity: CommandIdentity) -> DispatchView:
        return self.view(
            identity,
            "旅行器具",
            banner="材料制作和转换已停用，未扣费。可以在 /猪猪商城 派遣 查看器具。",
            panels=tuple(Panel(tool.name, (Line("效果", tool.summary),)) for tool in TOOLS),
            hints=("/派遣背包 查看已持有的器具；每趟最多携带1件。",),
        )

    @staticmethod
    def luggage_card(card: dict[str, Any]) -> Panel:
        return Panel(card["title"], (Line(card["members"], card["text"], "口袋行李券 · 旅行纪念"),))

    async def journal(self, session: DatabaseSession, identity: CommandIdentity, page: int) -> DispatchView:
        count = await session.fetch_one("SELECT COUNT(*) FROM dispatch_trips WHERE player_id=?", (identity.player_id,))
        pages = max(1, math.ceil(count[0] / 6))
        if not 1 <= page <= pages:
            raise DispatchError(f"游记只有{pages}页。")
        rows = await session.fetch_all(
            "SELECT * FROM dispatch_trips WHERE player_id=? ORDER BY sequence DESC LIMIT 6 OFFSET ?",
            (identity.player_id, (page - 1) * 6),
        )
        panels = []
        for row in rows:
            snapshot, state = json.loads(row["snapshot_json"]), json.loads(row["progress_json"])
            panels.append(
                Panel(
                    f"{REGIONS_BY_ID[snapshot['region_id']].name} · {_STATUS[row['status']]}",
                    (
                        Line(
                            "旅程",
                            row["trip_id"],
                            f"第{row['slot']}队 · {local_time(row['starts_ms'])} 出发 · 计划{snapshot['hours']}h",
                        ),
                        Line("队员", "、".join(m["name"] for m in snapshot["members"])),
                        Line(
                            "旅行收获",
                            f"已完成{row['processed_blocks']}块 · 奇遇{len(state['events'])}次",
                            "正常完成" if row["status"] == "completed" else "仅完整4小时块有效",
                        ),
                    ),
                )
            )
        return self.view(
            identity,
            "猪猪游记",
            panels=tuple(panels),
            page=page,
            page_count=pages,
            banner="每趟旅行都有独立记录；重复查看不会重复发奖。" if rows else "尚未出发，第一本游记正在等你。",
            hints=("/派遣游记 页码　/派遣游记 旅程编号　/派遣游记 纪念品",),
        )

    async def trip_detail(
        self, session: DatabaseSession, identity: CommandIdentity, trip: dict[str, Any]
    ) -> DispatchView:
        snapshot, state = json.loads(trip["snapshot_json"]), json.loads(trip["progress_json"])
        choices = {
            row["choice_id"]: (row["selected"], row["definition_version"])
            for row in await session.fetch_all(
                """SELECT c.choice_id,c.selected,f.definition_version FROM dispatch_choices c
                LEFT JOIN activity_facts f ON f.player_id=c.player_id AND f.source_type='dispatch'
                  AND f.source_id=c.trip_id AND f.subevent_id='choice:' || c.choice_id
                WHERE c.trip_id=? AND c.player_id=?""",
                (trip["trip_id"], identity.player_id),
            )
        }
        panels = [
            Panel(
                "本次收获",
                reward_lines(state.get("rewards", [])),
                "奖励已入账，未选奇遇另行结算；展示的是本趟变化，非当前背包余额。"
                if trip["status"] != "traveling"
                else "返程或召回时统一入账。已完成块的随机结果固定，不因查看而改变。",
            )
        ]
        if state.get("luggage_card"):
            panels.append(self.luggage_card(state["luggage_card"]))
        if state.get("achievement_story"):
            story = state["achievement_story"]
            panels.append(
                Panel(story["title"], (Line(story["region"], story["text"], "原创旅行纪念 · 不增加奇遇或自然纪念品"),))
            )
        if snapshot.get("coupon_uses"):
            panels.append(
                Panel(
                    "本趟成就券",
                    tuple(Line(u["name"], f"使用后剩余{u['remaining']}张") for u in snapshot["coupon_uses"]),
                )
            )
        for event in state["events"]:
            rows = []
            choice_id = event.get("choice_id")
            selected, claimed_version = choices.get(choice_id, (None, None))
            # 结算过的旧游记按原奖励展示，旧旅程跨版本领取的奇遇按实际领取版本展示。
            historical = claimed_version == 1 if choice_id else "balances" in state
            for index, option in enumerate(event["options"], 1):
                suffix = "（已选）" if selected == index else ("（未选）" if selected is not None else "")
                rows.append(
                    Line(
                        f"候选{index}{suffix}" if len(event["options"]) == 2 else "奇遇收获",
                        option_text(option, historical=historical),
                        option["story"],
                    )
                )
            hint = "第10次探索保底命中" if event["forced"] else "探索偶遇"
            if choice_id and selected is None:
                hint += f" · /派遣奇遇 {event['choice_id']} 1 或 2"
            panels.append(Panel(f"第{event['block']}块 · {local_time(event['at_ms'])}", tuple(rows), hint))
        displayed_members = []
        for member in snapshot["members"]:
            if trip["status"] == "traveling":
                displayed_members.append(member)
            else:
                hours = member["hours"] + state["settled_hours"]
                displayed_members.append({**member, "hours": hours, "proficiency": proficiency(hours)})
        return self.view(
            identity,
            f"{REGIONS_BY_ID[snapshot['region_id']].name} · {_STATUS[trip['status']]}",
            subtitle=f"猪猪游记 · {trip['trip_id']}",
            scene_key=snapshot["region_id"],
            panels=tuple(panels),
            pigs=tuple(pig_card(m) for m in displayed_members),
            stats=(
                Line("出发", local_time(trip["starts_ms"])),
                Line("返程", local_time(trip["settled_ms"] or trip["ends_ms"])),
                Line("有效旅行", f"{trip['processed_blocks'] * 4}h", f"计划{snapshot['hours']}h"),
            ),
            hints=("/猪币账本 查看当前收支；/派遣游记 返回列表。",),
        )

    async def souvenirs(self, session: DatabaseSession, identity: CommandIdentity, page: int) -> DispatchView:
        if not 1 <= page <= 3:
            raise DispatchError("纪念品册共有3页。")
        owned = {
            row[0]
            for row in await session.fetch_all(
                "SELECT souvenir_id FROM dispatch_souvenirs WHERE player_id=?",
                (identity.player_id,),
            )
        }
        entries = [(region, i, name) for region in REGIONS for i, name in enumerate(region.souvenirs)]
        rows = tuple(
            Line(name, "已收藏" if souvenir_id(region.region_id, i) in owned else "未发现", region.name)
            for region, i, name in entries[(page - 1) * 8 : page * 8]
        )
        return self.view(
            identity,
            "把风景带回家",
            panels=(Panel("20枚自然纪念品", rows),),
            page=page,
            page_count=3,
            banner=f"已收藏{len(owned)}/20 · 照相机只在纪念品分支优先未拥有，不增加奇遇概率。",
            hints=(f"/派遣游记 纪念品 页码；重复自然纪念品会自动兑换{DUPLICATE_SOUVENIR_COINS}猪币。",),
        )

    async def choices(self, session: DatabaseSession, identity: CommandIdentity) -> DispatchView:
        rows = await session.fetch_all(
            "SELECT * FROM dispatch_choices WHERE player_id=? AND selected IS NULL ORDER BY rowid LIMIT 3",
            (identity.player_id,),
        )
        panels = tuple(
            Panel(
                f"奇遇 {row['choice_id']}",
                tuple(
                    Line(f"候选{index}", option_text(option), option["story"])
                    for index, option in enumerate(json.loads(row["options_json"]), 1)
                ),
                f"/派遣奇遇 {row['choice_id']} 1 或 2",
            )
            for row in rows
        )
        return self.view(
            identity,
            "旅行的岔路口",
            panels=panels,
            banner="选择不影响猪猪返程；下次出发时未选择项会按原出发偏好自动领取。" if rows else "没有待选择奇遇。",
            hints=("候选在探索时已固定，重启、重发或换序查看不会重抽。",),
        )
