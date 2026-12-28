"""发放图只展示汇总和群昵称，不把全员ID清单塞进群消息。"""

from __future__ import annotations

import json
from dataclasses import dataclass

from ..domain.errors import RenderError
from ..domain.models import CommandReceipt
from ..domain.sp_bands import SP_BANDS, SPBand
from ..domain.tour_catalog import THEMES_BY_ID
from .models import EconomyReceiptRowViewModel as Row
from .models import EconomyReceiptViewModel, MediaSlot


def admin_grant_view(receipt: CommandReceipt) -> EconomyReceiptViewModel:
    data = json.loads(receipt.result_json)
    if receipt.result_type == "admin-asset-grant":
        return EconomyReceiptViewModel(
            eyebrow="猪管奖励 · 已存入背包",
            title="奖励已送达",
            badge_label="发放数量",
            badge_value="1",
            summary=f"{'★' * int(data['rarity'])} {data['display_name']}",
            rows=(Row("领取玩家", data.get("target_display_name", "指定玩家")), Row("资产编号", data["short_code"])),
            note="可在猪猪背包或美食背包查看。",
        )
    all_players = bool(data["all_players"])
    players = data["players"]
    total = int(data["granted_total"])
    rows = [
        Row("发放范围", f"本群 {len(players)} 人" if all_players else players[0]["display_name"]),
        Row("每人数量", str(data["quantity"])),
        Row("实际发放合计", str(total)),
    ]
    notes = [data["usage"]]
    if data["storage"] == "upgrade":
        notes.append("每份提升1级，达到10级后不再增加；实际发放合计仅统计本次新增等级。")
        if not all_players:
            rows.append(Row("当前等级", f"Lv.{players[0]['quantity_after']}"))
    elif not all_players and data["storage"] not in {"pig", "food"}:
        rows.append(Row("发放后库存", str(players[0]["quantity_after"])))
    if not all_players and data["storage"] in {"pig", "food"}:
        codes = [asset["short_code"] for asset in players[0]["assets"]]
        notes.append("资产编号：" + "、".join(codes[:8]) + ("；其余请在背包查看。" if len(codes) > 8 else "。"))
    if all_players:
        notes.append("奖励已直接到账，无需重复领取。")
    return EconomyReceiptViewModel(
        eyebrow="猪管奖励 · " + data["category"],
        title="全群奖励已送达" if all_players else "奖励已送达",
        badge_label="领取玩家",
        badge_value=f"{len(players)} 人",
        summary=data["display_name"],
        rows=tuple(rows),
        note=" ".join(notes),
    )


@dataclass(frozen=True, slots=True)
class SPGrantRow:
    spec: SPBand
    band_name: str
    short_code: str
    first: bool
    dessert_name: str
    dessert_code: str
    edition_code: str = ""


@dataclass(frozen=True, slots=True)
class SPGrantView:
    player: str
    rows: tuple[SPGrantRow, ...]
    spotlight: SPGrantRow
    first_count: int
    dessert_count: int
    slot: MediaSlot


def admin_sp_grant_view(receipt: CommandReceipt) -> SPGrantView:
    """只从已提交的发放记录生成回执，不读取今天的库存或重新判定首获。"""
    data = json.loads(receipt.result_json)
    grants = data["grants"]
    rows = []
    seen = set()
    for item in grants:
        band = item["band"]
        if band not in SP_BANDS or band in seen or not isinstance(item["first"], bool):
            raise RenderError("SP 发放明细无效")
        seen.add(band)
        dessert = item.get("dessert") or {}
        rows.append(
            SPGrantRow(
                SP_BANDS[band],
                THEMES_BY_ID[band].band_name,
                item["short_code"],
                item["first"],
                dessert.get("name", ""),
                dessert.get("short_code", ""),
                f"{item['edition_number']:08d}" if item.get("edition_number") else "",
            )
        )
    if not rows:
        raise RenderError("SP 发放明细为空")
    # 合集只播一个代表舞台，优先本次首获，所有其他乐队的结算始终可读。
    spotlight = next((row for row in rows if row.first), rows[0])
    return SPGrantView(
        player=data.get("target_display_name") or "指定玩家",
        rows=tuple(rows),
        spotlight=spotlight,
        first_count=sum(row.first for row in rows),
        dessert_count=sum(bool(row.dessert_name) for row in rows),
        slot=MediaSlot(40, 40, 416, 416) if len(rows) == 1 else MediaSlot(850, 30, 232, 232),
    )
