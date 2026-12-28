"""核验抓猪实际导出的组件。只读取本机代码与路由快照，不启动 QQ 或生产实例。"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from pig_catcher.commands.help import HELP_TOPICS, format_help
from pig_catcher.version import PLUGIN_VERSION
from tests.helpers import create_plugin

ADMIN = "管理员"
# 每个入口的第一条示例进入索引；后续为备用写法或兼容别名。
CASES = {
    "抓猪与图鉴": {
        "help": ["/抓猪帮助", "/抓猪帮助 /猪猪背包", "/抓猪帮助 额度", "/抓猪帮助 快捷", "@小猪 /抓猪帮助 背包",
                 "/抓猪帮助 器材", "/抓猪帮助 /器材一键满级", "/抓猪帮助 昵称",
                 "/生日", "/生日历", "/生日历 3", "/生日历12月", "/生日图鉴"],
        "catch": ["/抓猪", "/抓群友", "/抓猪 雷晶猪", "/抓群友 雾芽猪", "/抓猪 报时猪"],
        "profile": [
            "/抓猪状态",
            "/抓猪额度",
            "/抓猪档案",
            "/抓猪状态 加成",
            "/抓猪状态 做菜加成 2",
            "<@!1234> /抓猪额度",
        ],
        "inventory": ["/猪猪背包 六星", "/猪猪背包 六星 排序：重量", "/猪猪背包 1 品质=4 排序=价值"],
        "catalog": ["/猪猪百科 爱丽丝猪",
                    "/猪猪图鉴 奇镜", "/猪猪百科 奇镜", "/猪猪图鉴 未收集", "/猪猪图鉴 品质=未收集", "/猪猪图鉴 第2页",
                    "/猪猪百科", "/猪猪百科 日菜", "/猪猪百科 SP 第2页", "/猪猪图鉴 百科 KFC猪",
                    "/猪猪百科 ksm", "/猪猪百科 Kasumi", "/猪猪百科 pp", "/猪猪百科 AG摩卡猪"],
        "pig_detail": ["/猪猪详情 上流猪#AB12CD34", "/抓猪详情 上流猪#AB12CD34",
                       "/展示猪猪 SP·迷星企鹅猪#00000001", "/猪猪展示 报时猪", "/猪猪详情 ksm",
                       "/展示猪猪 落日", "/展示猪猪 落日#00000001"],
        "food_inventory": ["/美食背包 藏品", "/美食背包 1", "/美食背包 五星"],
        "food_catalog": ["/美食图鉴 未收集", "/美食图鉴 品质=未收集", "/美食图鉴 五星 第1页"],
        "food_detail": ["/美食详情 猪饭#AB12CD34", "/美食详情 藏品·存档点苏打冻#AB12CD34"],
        "favorite": ["/收藏 猪猪 上流猪", "/取消收藏 美食 猪饭"],
        "toggle_baogian": ["/切换 猪保千 AB12CD34"],
        "toggle_uika": ["/切换 初华猪 AB12CD34"],
    },
    "做菜与效果": {
        "cook": ["/做菜 上流猪"],
        "batch_cook": ["/批量做菜 四星"],
        "eat": ["/吃菜 存档点苏打冻", "/吃菜 猪饭", "/使用美食 猪饭"],
        "eat_confirmation": ["/是", "/否"],
        "reset_quota_chance": ["/重置额度"],
        "roulette": ["/转轮盘"],
        "domain_expansion": ["/领域展开 伏魔御厨子"],
        "lapse_blue": ["/术式顺转 苍"],
        "reversal_red": ["/术式反转 赫"],
        "hollow_purple": ["/虚式 茈"],
    },
    "商城与道具": {
        "store": ["/猪猪商城", "/猪猪商城 派遣", "/猪猪商城 巡演", "/猪猪商城 对战"],
        "purchase": ["/购买 幸运猪哨 1", "/购买 区域地图 1", "/购买 整理箱", "[CQ:at,qq=1234] /购买 主厨香料 3"],
        "upgrade": ["/升级 猪饲料", "/升级 厨具", "/升级 饲料"],
        "ledger": ["/猪币账本 1"],
        "item_bag": ["/道具背包 1"],
        "use_item": ["/使用道具 主厨香料 3"],
        "cancel_item": ["/取消道具 做菜"],
        "reward_coupon": ["/使用奖励券 猪猪自选券 地球猪", "/使用奖励券 编号修改券 收藏号 落日#00000001 947",
                          "/使用奖励券 取消"],
        "sell_pig": ["/售卖猪猪 上流猪"],
        "sell_food": ["/售卖美食 猪饭"],
        "batch_sell": ["/批量售卖 美食 猪寿司拼盘", "/批量售卖 猪猪"],
        "enable_batch_keep": ["/开启批量保留"],
        "disable_batch_keep": ["/关闭批量保留"],
    },
    "交易与红包": {
        "gift": ["/猪猪赠送 上流猪 @成员", "/美食赠送 猪饭 @成员"],
        "trade_offer": ["/猪猪交易 上流猪 @成员 100", "/美食交易 猪饭 @成员 100"],
        "trade_accept": ["/接受交易 AB12CD34"],
        "trade_reject": ["/拒绝交易 AB12CD34"],
        "trade_cancel": ["/取消交易 AB12CD34"],
        "trade_list": ["/我的交易 待处理 1"],
        "red_packet": ["/发红包 100 5 猪运亨通"],
        "claim_red_packet": ["/抢红包"],
        "red_packet_detail": ["/红包"],
    },
    "展示与排行": {
        "ranking": ["/猪猪排行 综合 1"],
        "records": ["/猪猪纪录 1"],
        "daily_giants": ["/今日巨物"],
        "showcase": ["/设置展示 猪猪 上流猪", "/设置展示 猪猪 落日", "/设置展示 美食 樱桃派",
                     "/设置展示 美食 取消", "/设置展示 美食 藏品·存档点苏打冻#AB12CD34"],
        "weekly_competition": ["/抓猪线 1", "/zzx 1"],
    },
    "成就与奖励": {
        "achievements": ["/猪猪成就"],
        "achievement_detail": ["/成就详情 第一次伸手"],
        "achievement_ranking": ["/成就排行 1"],
        "achievement_equip": ["/佩戴成就 抓猪冲刺！！！"],
        "theme": ["/主题背景", "/主题背景 经典", "/主题背景 舞台", "/主题背景 自动"],
        "achievement_badges": ["/成就徽章", "/成就徽章 卸下 1"],
        "achievement_unequip": ["/取消佩戴成就"],
        "achievement_chest": ["/打开成就宝箱 抓猪"],
        "achievement_memorial_pig": ["/领取成就纪念猪 地球猪"],
        "achievement_reforge": ["/重铸编号 猪猪 AB12CD34 DC43BA21", "/重铸编号 收藏号 00000001 947",
                                 "/重铸编号 收藏号 落日#00000001 947"],
        "achievement_ticket": ["/使用成就券 口袋行李券"],
        "activity_rewards": ["/成就奖励 1", "/成就奖励 取消"],
    },
    "派遣与巡演": {
        "dispatch": ["/猪猪派遣 自动 回声矿洞", "/猪猪派遣 编队 1 苯猪、野猪", "/猪猪派遣 确认"],
        "dispatch_bag": ["/派遣背包 配方", "/派遣背包 制作 区域地图 2"],
        "dispatch_encounter": ["/派遣奇遇"],
        "dispatch_journal": ["/派遣游记 1"],
        "band": ["/我的猪猪乐队", "/组建乐队 星光", "/乐队编队 1 偶像猪、天才猪、武士道猪", "/乐队练习 偶像猪",
                 "/我的猪猪乐队 器材", "/我的猪猪乐队 器材 升级", "/升级器材", "/器材升级", "/器材一键满级"],
        "tour": ["/猪猪巡演 自动 Pastel＊Palettes", "/猪猪巡演 自动", "/巡演继续", "/巡演一键",
                 "/猪猪巡演 配队 pp", "/猪猪巡演 配队 ppp", "/猪猪巡演 自动 go",
                 "/猪猪巡演 配队 ag", "/猪猪巡演 自动 ag",
                 "/猪猪巡演 器材升级", "/猪猪巡演 确认", "/猪猪巡演 取消"],
        "tour_journal": ["/巡演游记 1"],
        "joint_tour": ["/巡演联演 @成员", "/巡演联演 接受"],
    },
    "双人对战": {
        "battle_pig": ["/战斗猪", "/战斗猪 轮盘 三月七猪", "/战斗猪 强化", "/战斗猪 确认"],
        "battle_challenge": ["/比划比划 @成员", "/比划比划 自动 @成员", "/比划比划 接受", "/比划比划 取消"],
        "battle_count": ["/出招数"],
        "battle_move": ["/出招"],
        "battle_status": ["/对战状态"],
        "battle_history": ["/对战记录 1"],
        "battle_loot": ["/战利品抓猪"],
    },
    ADMIN: {
        "admin_help": ["/猪管帮助"],
        "admin_blacklist": ["/猪管黑名单"],
        "admin_grant_coins": ["/猪管发币 @成员 100"],
        "admin_grant_coins_all": ["/猪管全员发币 100"],
        "admin_deduct_coins": ["/猪管扣币 @成员 100"],
        "admin_deduct_coins_all": ["/猪管全员扣币 100"],
        "admin_grant_asset": ["/猪管发猪 @成员 上流猪", "/猪管发菜 @成员 猪饭", "/猪管全员发放猪猪 上流猪"],
        "admin_grant_mirror": ["/猪管发奇镜 自己 爱丽丝猪", "/猪管发奇镜 @成员 全部"],
        "admin_grant_collectible": [
            "/猪管发藏品美食 自己 存档点苏打冻", "/猪管发藏品美食 @成员 星愿草莓生日蛋糕",
        ],
        "admin_grant_sp": [
            "/猪管发SP @成员 迷星企鹅猪", "/猪管发SP @成员 全部", "/猪管发SP 自己 全部",
            "<@!bot> /猪管发sp <@!member> SP·迷星企鹅猪",
        ],
        "admin_grant_resource": ["/猪管发放 列表 1", "/猪管发道具 @成员 主厨香料 1", "/猪管全员发券 编号修改券 1"],
        "admin_remove_asset": ["/猪管删猪 @成员 上流猪#AB12CD34", "/猪管删菜 @成员 猪饭#AB12CD34"],
        "admin_red_packet": ["/猪管发红包 100 5"],
        "admin_regulation": ["/猪管监管"],
        "admin_regulation_release": ["/猪管监管解除 AB12CD34 复核完成"],
        "admin_reset_player_quota": ["/猪管重置玩家 @成员"],
        "admin_reset_battle_quota": ["/猪管重置比划 @成员"],
        "reset_quota": ["/重置"],
    },
}
NEGATIVE = (
    "抓猪",
    "大家一起抓猪吗",
    "能帮我/抓猪吗",
    "今晚吃菜",
    "是",
    "否",
    "我想/重置额度",
    "我在玩/抓猪",
    "/抓猪了",
    "/猪猪百科全书",
    "我想看看/猪猪百科 日菜",
    "/抓猪额度 2",
    "/猪管",
    "/猪管全员发SP 全部",
    "帮我/生日", "/生日快乐", "/生日历 12月 3",
    "能帮我/猪管发SP 自己 全部吗",
    "/猪管发SP猪",
    "/购买 壁纸",
    "/升级 等级",
    "/器材一键满级了",
    "怎么/升级器材",
    "/使用道具栏",
    "/clear",
    "/pm",
    "/assign_id",
    "🦌",
)
SAMPLES = {"pig_catcher_" + name: examples for group in CASES.values() for name, examples in group.items()}


def exports() -> tuple[dict, list]:
    plugin = create_plugin()
    components = plugin.get_components()
    commands = {item["name"]: item["metadata"] for item in components if item["type"] == "COMMAND"}
    cards = [item for item in components if item["type"] == "HOME_CARD"]
    if (
        len(components) != 95
        or len(commands) != 94
        or set(commands) != set(SAMPLES)
        or sum(map(len, CASES.values())) != 94
        or len(cards) != 1
        or cards[0]["name"] != "pig_catcher_quota_control"
        or cards[0]["metadata"]["title"] != "抓猪运营管理"
    ):
        raise ValueError(f"组件清单与验收基线不符，缺少或新增 {sorted(set(commands) ^ set(SAMPLES))}")
    for item in components:
        meta = item["metadata"]
        if not meta["enabled"] or not callable(getattr(plugin, meta["handler_name"], None)):
            raise ValueError(f"组件未启用或未绑定处理函数 {item['name']}")
    return commands, cards


def peer_routes(snapshot: Path) -> dict[str, str]:
    entries = json.loads(snapshot.read_text(encoding="utf-8-sig"))
    others = [row for row in entries if row["enabled"] and not row["id"].startswith("local.pig-catcher.")]
    peers = {row["id"]: row["pattern"] for row in others}
    if not peers or len(peers) != len(others):
        raise ValueError("快照中缺少其他已启用命令或存在重复标识")
    return peers


def public_words() -> set[str]:
    return {word for topic in ("", *HELP_TOPICS) for word in re.findall(r"(?<![\w/])/([^\W_]+)", format_help(topic))}


def verify(peers: dict[str, str]) -> dict:
    commands, cards = exports()
    compiled = {name: re.compile(meta["command_pattern"]) for name, meta in commands.items()}
    external = {name: re.compile(pattern) for name, pattern in peers.items()}
    rows = []
    examples = 0
    public = set()
    for category, cases in CASES.items():
        for suffix, samples in cases.items():
            name = f"pig_catcher_{suffix}"
            for sample in samples:
                matched = [key for key, pattern in compiled.items() if pattern.search(sample)]
                colliding = [key for key, pattern in external.items() if pattern.search(sample)]
                if matched != [name] or not compiled[name].fullmatch(sample) or colliding:
                    raise ValueError(f"{sample} 预期 {name}，抓猪命中 {matched}，其他命中 {colliding}")
                examples += 1
                if category != ADMIN and sample.startswith("/"):
                    public.add(sample.split()[0][1:])
            rows.append(
                {
                    "category": category,
                    "command": name,
                    "samples": samples,
                    "handler": commands[name]["handler_name"],
                    "description": commands[name]["description"],
                    "unique_match": True,
                }
            )
    for text in NEGATIVE:
        if any(pattern.search(text) for pattern in compiled.values()):
            raise ValueError(f"抓猪误接了其他文本 {text}")
    words = public_words()
    if words - public:
        raise ValueError(f"帮助可见命令缺少路由样例 {sorted(words - public)}")
    return {
        "version": PLUGIN_VERSION,
        "commands": len(rows),
        "home_card": cards[0]["name"],
        "unique_examples": examples,
        "peer_ids": sorted(peers),
        "help_topics": len(HELP_TOPICS),
        "help_command_words": len(words),
        "negative": list(NEGATIVE),
        "categories": {name: len(items) for name, items in CASES.items()},
        "checks": rows,
    }


def command_index(result: dict) -> str:
    lines = [
        "# 抓猪命令索引",
        "",
        f"适用版本 {result['version']}。共 {result['commands']} 个命令入口，包含 {len(CASES[ADMIN])} 个管理员入口。"
        "另有一张「抓猪运营管理」卡片。",
        "",
        "优先查看群内的 `/抓猪帮助`。输入 `/抓猪帮助 /猪猪背包` 可查询背包用法。"
        "用 `/抓猪状态` 或 `/抓猪额度` 查看当前次数。`/重置额度` 会消耗已有机会，`/重置` 仅供管理员使用。",
        "",
        "发 `/抓猪帮助 器材` 查各级费用。`/升级器材`、`/器材升级`、`/猪猪巡演 器材升级` "
        "和 `/我的猪猪乐队 器材 升级` 都预览升一级，`/器材一键满级` 预览剩余等级总价。"
        "核对后 2 分钟内发 `/猪猪巡演 确认` 才扣猪币。",
        "",
        "角色昵称和罗马音可用于百科及本人持有的猪，例如 `/猪猪百科 ksm`、`/猪猪百科 Kasumi`、"
        "`/猪猪详情 ksm`。遇到多个候选时，选中目标的名称和编号再发。",
        "",
        "下表每个入口列出一条示例。请把编号换成自己的有效编号，涉及成员时使用平台的真实 @。"
        "出售、扣款、批量操作等会改变存档，请勿直接试发。实际权限与可用玩法由当前群配置和存档决定。",
        "",
        "本表核对 SDK 导出、样例唯一匹配与帮助命令覆盖。路由匹配不能证明账户权限、结算、渲染或 QQ 实际送达。"
        "同一入口的兼容写法见 `tools/verify_release_commands.py` 中的 `CASES`。组件名统一以 `pig_catcher_` 开头。",
    ]
    for category in CASES:
        lines.extend(["", f"## {category}", "", "| 示例 | 用途 | 组件后缀 |", "| --- | --- | --- |"])
        for row in result["checks"]:
            if row["category"] == category:
                suffix = row["command"].removeprefix("pig_catcher_")
                note = row["description"].replace("|", "、").replace("\n", " ")
                lines.append(f"| `{row['samples'][0]}` | {note} | `{suffix}` |")
    lines += [
        "",
        "## 更新索引",
        "",
        "从插件开发目录运行以下命令。传入当前宿主导出的命令快照，每项包含 id、pattern 和 enabled。"
        "脚本读取开发版导出的抓猪组件，只用快照中其他已启用的路由做冲突检查。",
        "",
        "```powershell",
        "python -B -X utf8 -m tools.verify_release_commands --commands-json commands.json --index docs/命令索引.md",
        "```",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commands-json", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--index", type=Path)
    args = parser.parse_args()
    result = verify(peer_routes(args.commands_json))
    if args.evidence_dir:
        args.evidence_dir.mkdir(parents=True, exist_ok=True)
        (args.evidence_dir / "routes.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    if args.index:
        args.index.parent.mkdir(parents=True, exist_ok=True)
        args.index.write_text(command_index(result), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "checks"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
