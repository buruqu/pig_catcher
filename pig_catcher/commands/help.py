"""按真实路由、配置和商品定义生成可复制的分专题帮助；不读取玩家状态。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import PigCatcherConfig
from ..domain.feature_shop import FEATURE_SHOP_PRODUCTS, FEATURE_SHOP_SYSTEM_LABELS
from ..domain.gameplay import ITEM_DEFINITIONS
from ..domain.mirrors import CLUE_CAP, CLUE_MIRRORS, DAILY_CLUE_LIMIT
from ..domain.tour_catalog import EQUIPMENT_COSTS, TOUR_COUPON_HELP, TOUR_TICKET_RULE

_EQUIPMENT_PRICES = tuple(cost["coins"] for cost in EQUIPMENT_COSTS)


@dataclass(frozen=True, slots=True)
class HelpLine:
    text: str
    gate: str = "always"


@dataclass(frozen=True, slots=True)
class HelpTopic:
    commands: tuple[HelpLine, ...]
    notes: tuple[str | HelpLine, ...] = ()
    related: tuple[str, ...] = ()
    gate: str = ""


# gate 与 plugin.py 命令的真实开关一致；奖励库存不依赖成就统计或商店道具开关。
_TOPICS: dict[str, HelpTopic] = {
    "抓猪": HelpTopic(
        (
            HelpLine("/抓猪", "catch"),
            HelpLine("/生日　/生日历 [月份]　/生日图鉴", "birthday"),
            HelpLine("/吃菜 生日蛋糕　每份 10 次生日 SP 邂逅，每次 2%，吃完保留藏品", "birthday"),
            HelpLine("/抓群友", "catch"),
            HelpLine("/抓猪状态（也可用 /抓猪额度）", "profile"),
            HelpLine("/抓猪状态 加成 [页码]；/抓猪状态 做菜加成 [页码]（最近一次明细）", "profile"),
        ),
        (
            "额度按时段刷新，不是每到整点刷新；临时、今日、限时和专属额度按各自期限结算。",
            "结果卡显示本次最终概率、使用的加成与剩余次数；专属额度不挤占普通额度。",
            "等级概率收益到 Lv.21 封顶；后续里程碑给猪币，称号可在展示中看见。",
            "不同平台和群的数据分别保存；两个入口对应同一现实群，也不会自动合并账号。",
        ),
        ("背包", "奇镜", "SP", "叠加"),
    ),
    "背包": HelpTopic(
        (
            HelpLine("/猪猪背包 [页码] [品质=数字] [排序=方式]", "inventory"),
            HelpLine("/猪猪背包 1 品质=4 排序=价值", "inventory"),
            HelpLine("/猪猪背包 六星 排序：重量", "inventory"),
            HelpLine("/猪猪图鉴 未收集", "catalog"),
            HelpLine("/猪猪百科 日菜 — 输入猪名、角色或乐队，查看怎样获得", "catalog"),
            HelpLine("/猪猪图鉴 SP — 查看各团收藏与邂逅机会", "catalog"),
            HelpLine("/猪猪图鉴 奇镜 — 查看天气、报时、派遣线索和获得条件", "catalog"),
            HelpLine("/猪猪图鉴 第1页（每页12项，不填页码看完整图鉴）", "catalog"),
            HelpLine("/美食图鉴 第1页", "food_catalog"),
            HelpLine("/猪猪详情 ksm", "inventory"),
            HelpLine("/猪猪详情 落日", "inventory"),
            HelpLine("/猪猪详情 落日#00000001", "inventory"),
            HelpLine("/猪猪详情 <猪名#短编号> — 普通猪", "inventory"),
            HelpLine("/美食背包 [页码] [品质=数字] [排序=方式]", "food_inventory"),
            HelpLine("/美食详情 AB12CD34", "food_inventory"),
            HelpLine("/美食详情 <美食名#短编号>", "food_inventory"),
            HelpLine("/猪猪图鉴 [品质=数字]；/猪猪图鉴 品质=未收集", "catalog"),
            HelpLine("/美食图鉴 [品质=数字]；/美食图鉴 品质=未收集", "food_catalog"),
            HelpLine("/收藏 <猪猪|美食> <名称[#编号]>", "inventory"),
            HelpLine("/取消收藏 <猪猪|美食> <名称[#编号]>", "inventory"),
            HelpLine("/切换 猪保千 [短编号]；/切换 初华猪 [短编号]", "catch"),
        ),
        (
            "页码从 1 开始，品质可选 1 至 6。背包默认按价值排序，图鉴省略页码时看完整列表。",
            "猪猪排序：获得时间、品质、价值、体型、重量、名称；美食排序：获得时间、品质、价值、份量、名称。",
            "猪猪、美食都能用全名、唯一简称或直接输入 8 位编号。普通短编号可用 4 至 16 位字母或数字，不区分大小写。",
            HelpLine(
                "选自己的猪也能用角色昵称或罗马音，如 ksm、Kasumi。遇到多个候选，复制目标的名称和编号再发。",
                "inventory",
            ),
            HelpLine("SP·绯红落日猪可简称落日。有收藏号的猪只显示收藏号，不同款重号时用 落日#00000001。", "inventory"),
            "按名称收藏会标记所有符合条件的同名资产；收藏猪菜不会被消耗、转让或批量选中。",
            "旅行中、交易中、乐队或战斗保护也会限制处置，取消收藏不等于解除这些保护。",
            HelpLine("有多只同名换装猪时填写短编号。切换只更换立绘，属性不变。", "catch"),
        ),
        ("百科", "展示", "改号", "批量"),
    ),
    "做菜": HelpTopic(
        (
            HelpLine("/做菜 [猪名[#短编号]]", "cook"),
            HelpLine("/吃菜 [美食名[#短编号]]", "eat"),
            HelpLine("/使用美食 <美食名[#短编号]>", "eat"),
            HelpLine("/是；/否（仅确认最后一份同名菜）", "eat"),
            HelpLine("/美食背包 [页码] [品质=数字] [排序=方式]", "food_inventory"),
            HelpLine("/美食详情 AB12CD34", "food_inventory"),
            HelpLine("/美食详情 <美食名#短编号>", "food_inventory"),
        ),
        (
            "猪名和菜名可用唯一简称或 8 位编号。只填全名时选最低价值的可用同名资产，跳过收藏、占用或受保护的资产。",
            "省略名称时仅在可用的1至3星中自动选择，不会随手消耗高星。",
            HelpLine("吃菜仅剩最后一份可食用同名菜时，30秒内 /是 执行、/否 退出，超时自动取消。", "eat"),
            HelpLine("/美食背包 藏品 — 苏打冻和 SP 应援甜品享用后可查看、展示，不能再次使用或出售。", "food_inventory"),
            HelpLine("精确填写名称#编号可直接吃菜，但不能绕过收藏或其他保护。", "eat"),
            HelpLine("1至5星猪不会做出六星菜；六星猪才有对应的六星做菜通道。", "cook"),
            HelpLine("KFC、宿傩、五条的专属菜只来自对应原料，不进入其他原料的通用菜池。", "cook"),
            "菜品详情显示这份菜的实际效果；已有实例可能保留获得时的效果快照。",
        ),
        ("批量", "叠加", "术式"),
    ),
    "批量": HelpTopic(
        (
            HelpLine("/批量做菜 [品质]；例如：/批量做菜 四星", "cook"),
            HelpLine("/批量售卖 <猪猪|美食> [品质]", "sell"),
            HelpLine("/批量售卖 美食 <菜名>；例如：/批量售卖 美食 猪寿司拼盘", "sell"),
            HelpLine("/开启批量保留", "batch"),
            HelpLine("/关闭批量保留", "batch"),
        ),
        (
            "不写品质默认只处理1至3星；明确品质可选1至5星。按菜名批售同样不含六星。",
            "默认每种联动猪保留价值最高的1只，不是把所有联动猪都留下。",
            "开启批量保留后，其他猪猪或美食也按每种模板保留一件最高价值实例；这是统一开关，不填类型。",
            "收藏、锁定和受保护的资产先排除，不作为可消耗候选；同价按固定编号顺序选择。",
            HelpLine("普通道具与非六星菜的做菜效果可用于批量做菜，按实际结算逐次扣除并显示剩余。", "cook"),
            HelpLine("存在待使用的六星做菜加成时禁止批量做菜，请先单次处理；六星抓猪加成不因此拦截。", "cook"),
            "批量不以精确编号绕过保护；想处理留存的一件，请先明确取消保护并使用单件指令。",
        ),
        ("背包", "做菜", "商城"),
    ),
    "商城": HelpTopic(
        (
            HelpLine("/猪猪商城 [分类=全部|抓猪|做菜|升级]", "store"),
            HelpLine("/猪猪商城 派遣", "dispatch_store"),
            HelpLine("/猪猪商城 巡演", "tour_store"),
            HelpLine("/猪猪商城 对战", "battle_store"),
            HelpLine("/购买 <商品名称> [数量]", "store"),
            HelpLine("/升级 <猪饲料|厨具>", "store"),
            HelpLine("/售卖猪猪 [猪名[#编号]]", "sell"),
            HelpLine("/售卖美食 [美食名[#短编号]]", "sell"),
            HelpLine("/猪币账本 [页码]", "ledger"),
        ),
        (
            HelpLine("派遣、巡演、对战器具各自放在独立分商城，不会混入主商城“全部”。", "feature_store"),
            HelpLine("功能器具购买后直接进入对应玩法库存，在玩法流程中选择。", "feature_store"),
            "购买数量不等于立刻使用；单件售卖按名称选最低价值的可售资产，省略名称仅选1至3星。",
            "旧猪菜保留原有价值，新获得的资产采用当前数值；已收藏或占用的资产不可售卖。",
        ),
        ("道具", "批量", "叠加"),
    ),
    "道具": HelpTopic(
        (
            HelpLine("/道具背包 [页码]"),
            HelpLine("/重铸编号 收藏号 落日#00000001 947"),
            HelpLine("/使用道具 <道具名称> [连续使用数量]", "items"),
            HelpLine("/使用道具 主厨香料 3", "items"),
            HelpLine("/取消道具 <抓猪|做菜>", "items"),
            HelpLine("/使用奖励券 编号修改券 <猪猪|美食> <名称#编号> <新编号>"),
            HelpLine("/使用奖励券 猪猪自选券 <猪名>"),
            HelpLine("/使用奖励券 确认；/使用奖励券 取消"),
            HelpLine("/重铸编号 <猪猪|美食> <原编号> <新编号>"),
        ),
        (
            HelpLine("同名道具可填写数量安排连续使用，抓猪与做菜各有独立槽；重新安排会替换该槽的队列。", "items"),
            HelpLine("安排时不提前扣库存，兼容操作成功结算后逐次消耗，结果卡显示剩余次数。", "items"),
            HelpLine("取消只清空尚未使用的安排，不会重复发还库存；不兼容或被专属效果覆盖时不消耗。", "items"),
            "编号修改券按指令直接改号；猪猪自选券先预览，30秒内用专用确认执行，超时失效。",
            "SP 和奇镜猪使用收藏号，重号时加简称。普通猪和美食改短编号可填 4 至 16 位字母或数字，不区分大小写。",
            "奖励券每次只选择一张，不使用道具的连续队列；玩法券请看奖励帮助。",
        ),
        ("改号", "奖励", "商城", "叠加"),
    ),
    "红包": HelpTopic(
        (
            HelpLine("/发红包 <总猪币数> <红包个数> [祝福语]", "packets"),
            HelpLine("/抢红包 [红包编号]", "packets"),
            HelpLine("/红包 [红包编号]", "packets"),
        ),
        (
            "例如 /发红包 1000 10 祝大家猪运亨通！：从自己的余额拿出1000币，随机分给10人。",
            "每人对同一个红包限领一次；省略编号指向本群最新的未结束红包，可带编号抢较早红包。",
            "总额1～1000万猪币，拆成1～100份，每份至少1币；同时最多保留10个未领完红包。",
            "24小时未领完，剩余猪币自动退回发包人；猪管系统红包未领部分到期作废。",
            "红包不收交易税，也不占猪猪/美食赠送的每日次数；只是猪币分享，不是押注。",
            "红包只能在本群领取，原有插件访问黑名单仍生效。",
        ),
        ("商城", "交易"), "packets",
    ),
    "交易": HelpTopic(
        (
            HelpLine("/猪猪赠送 <猪名[#编号]> @成员", "gift"),
            HelpLine("/美食赠送 <美食名[#短编号]> @成员", "gift"),
            HelpLine("/猪猪交易 <猪名[#编号]> @成员 <猪币>", "trade"),
            HelpLine("/美食交易 <美食名[#短编号]> @成员 <猪币>", "trade"),
            HelpLine("/接受交易 <交易号>", "trade"),
            HelpLine("/拒绝交易 <交易号>", "trade"),
            HelpLine("/取消交易 <交易号>", "trade"),
            HelpLine("/我的交易 [全部|待处理|已完成|已拒绝|已取消|已过期] [页码]", "trade"),
        ),
        (
            "必须真实 @ 当前群的一位成员；请从QQ成员选择器点选，不要手敲昵称或猜测官方OpenID。",
            "猪名、菜名可填唯一简称或 8 位编号。收藏号有重号时用简称加编号，例如 落日#00000001。",
            "只写全名会选最低价值的可转让实例。收藏、占用及玩法保护不能绕过。",
            HelpLine("赠送立即结算，不另等接收确认。", "gift"),
            HelpLine("每人每天赠送2次、收赠2次，猪和美食共用次数；北京时间00:00刷新。", "gift"),
            HelpLine("交易由受邀人接受后同时转移资产和猪币，余额不足不会部分成交。", "trade"),
            "黑名单同时限制送出与接收；不同平台或群之间不能靠这些指令转移资产。",
        ),
        ("背包", "商城"),
    ),
    "排行": HelpTopic(
        (
            HelpLine("/猪猪排行 [综合|抓猪|美食|价值|巨物|数量|猪币] [页码]", "ranking"),
            HelpLine("/猪猪纪录 [页码]", "records"),
            HelpLine("/今日巨物", "records"),
            HelpLine("/展示猪猪 落日 — 单独展示，特殊款重播获得动画", "replay"),
            HelpLine("/设置展示 <猪猪|美食> <名称[#编号]>", "showcase"),
            HelpLine("/设置展示 <猪猪|美食> 取消", "showcase"),
        ),
        (
            "综合榜、持有资产与历史获得记录是不同指标，不等于周冲榜积分。",
            "今日巨物看今天实际抓获时的体长和体重，归属原抓获者，不因赠送或售出改写。",
            HelpLine("设置展示位只填名称时，自动选同名中价值最高的一件。可以展示收藏资产。", "showcase"),
        ),
        ("展示", "装扮", "周榜", "背包"),
    ),
    "成就": HelpTopic(
        (
            HelpLine("/猪猪成就 [分类] [页码]", "achievements"),
            HelpLine("/猪猪成就 指引 · 看下一步能完成什么", "achievements"),
            HelpLine("/猪猪成就 装扮 · 已有外观和佩戴口令", "achievements"),
            HelpLine("/猪猪成就 SP乐队 · 限定舞台套装", "achievements"),
            HelpLine("/成就详情 <完整成就名>", "achievements"),
            HelpLine("/成就排行 [页码]", "achievements"),
            HelpLine("/佩戴成就 <完整成就名>", "cosmetics"),
            HelpLine("/成就徽章 [查看 页码]；/成就徽章 <1|2|3> <徽章名或ID>", "cosmetics"),
            HelpLine("/成就徽章 卸下 <1|2|3>", "cosmetics"),
            HelpLine("/取消佩戴成就", "cosmetics"),
        ),
        (
            HelpLine("分类包括远行手账、巡演纪念、比划档案、三栖生活；隐藏条目解锁前不公开准确条件。", "achievements"),
            HelpLine("SP 应援甜品和苏打冻都是藏品美食。享用后发 /美食背包 藏品 查看。", "food_inventory"),
            HelpLine("首获 SP 自动解锁整套装扮。发 /佩戴成就 安可·迷星企鹅 换上对应的舞台背景。", "sp_outfit"),
            "佩戴会更新该奖励提供的外观部位（徽章默认第1位），其他部位保留；取消佩戴成就会全部卸下。",
            "徽章默认1格；获得500点里程碑的三格展示架后开放3格，徽章不能重复佩戴，周榜牌与宝箱徽章同样可用。",
            "成就统计关闭但周榜开启时，仍可佩戴已获得的周榜奖励。",
        ),
        ("装扮", "展示", "奖励", "周榜"),
    ),
    "奖励": HelpTopic(
        (
            HelpLine("/成就奖励 [页码]"),
            HelpLine("/使用成就券 <券名>；/成就奖励 使用 <玩法券名>"),
            HelpLine("/成就奖励 停用 <玩法券名>"),
            HelpLine("/使用奖励券 编号修改券 <猪猪|美食> <名称#编号> <新编号>"),
            HelpLine("/使用奖励券 猪猪自选券 <猪名>"),
            HelpLine("/使用奖励券 确认；/使用奖励券 取消"),
            HelpLine("/重铸编号 <猪猪|美食> <原编号> <新编号>"),
            HelpLine("/打开成就宝箱 <抓猪|做菜|图鉴|外观>", "achievements"),
            HelpLine("/领取成就纪念猪 <未收集的公共五星猪名>", "achievements"),
        ),
        (
            "奖励券不可赠送或交易；已拥有的奖励库存不因成就统计关闭而消失。",
            HelpLine("原材料和材料自选份已折算为猪币，可在 /猪币账本 查看。", "ledger"),
            "猪猪自选需30秒内用对应的专用确认，不能用 /是 代替。",
            "玩法券一次只选一张，触发后清除选择，不会自动连用下一张。",
            "路费券和行李券互斥；其他用途各有槽位。预览不扣券，实际出发、结算或开战等触发才扣。",
            HelpLine(TOUR_COUPON_HELP, "tour"),
            "不同确认入口互不代办；道具连续使用安排另见道具专题。",
        ),
        ("改号", "道具", "成就"),
    ),
    "周榜": HelpTopic(
        (
            HelpLine("/抓猪线 [页码]", "weekly"),
            HelpLine("/zzx [页码]", "weekly"),
            HelpLine("/佩戴成就 抓猪冲刺！！！", "weekly"),
            HelpLine("/佩戴成就 寿司拼盘大王", "weekly"),
        ),
        (
            "抓猪冲刺按抓猪价值累计，寿司拼盘大王只统计亲手做出的猪寿司拼盘份数。",
            "单次和批量做菜的额外出餐也计入。赠送、交易、发放、抽奖及群术式自动做菜不计入。",
            "寿司之后卖掉、吃掉或转赠不扣成绩。同分先达到者优先。",
            "以榜单显示的本期名称、起止时间和计分口径为准，平台与群分别统计。",
            "结算后前十名领奖：第一、第二、第三各有专属色段牌，第四至第十获得十牌。",
            "只有已结算获得的本期奖励可以佩戴；未结束活动不会提前发牌。",
        ),
        ("排行", "成就", "奖励"),
        "weekly",
    ),
    "派遣": HelpTopic(
        (
            HelpLine("/猪猪派遣 自动 回声矿洞", "dispatch"),
            HelpLine("/猪猪派遣 确认", "dispatch"),
            HelpLine("/猪猪派遣；/猪猪派遣 路线", "dispatch"),
            HelpLine("/猪猪派遣 自动 <路线> [4/8/12/24小时]", "dispatch"),
            HelpLine("/猪猪派遣 编队 1 苯猪、野猪", "dispatch"),
            HelpLine("/猪猪派遣 取消", "dispatch"),
            HelpLine("/猪猪派遣 出发 1 青草近郊 4小时", "dispatch"),
            HelpLine("/猪猪派遣 返程；/猪猪派遣 召回 1", "dispatch"),
            HelpLine("/派遣背包", "dispatch"),
            HelpLine("/派遣游记 [页码|旅程编号]；/派遣游记 纪念品 1", "dispatch"),
            HelpLine("/派遣奇遇；/派遣奇遇 <奇遇编号> <1或2>", "dispatch"),
            HelpLine("/猪猪派遣 帮助（器具与全部操作）", "dispatch"),
        ),
        (
            "自动模式只选路线即可，按路线特长、体型/重量和熟练度挑最佳空闲队，默认8小时且不带器具。",
            "手动模式仍可自由研究：最多3队，每队1至3只，至少一只1至3星、最多一只高星。",
            "编队、出发、召回各自预览后2分钟内确认，仅确认最后一项；收藏猪须精确编号并确认。",
            "时长4/8/12/24小时，每趟至多一个器具；派遣中的猪暂不能被消耗或转让。",
            "离线照常计时，到期奖励自动入账；返程记录不会丢。召回只结算完整4小时块，费用不退。",
            "完整返程每 4 小时带回 1 件对应奇镜线索。提前召回没有线索，普通抓猪概率和次数不变。",
            "、".join(f"{spec.route}得{spec.clue}" for spec in CLUE_MIRRORS.values()) + "。",
        ),
        ("奇镜", "奖励", "巡演", "对战"),
        "dispatch",
    ),
    "巡演": HelpTopic(
        (
            HelpLine("/猪猪巡演 自动", "tour"),
            HelpLine("/猪猪巡演 确认", "tour"),
            HelpLine("/猪猪巡演 自动 <乐队名>", "tour"),
            HelpLine("/猪猪巡演 自动配队 <乐队名>", "tour"),
            HelpLine("/猪猪巡演 配队 pp", "tour"),
            HelpLine("pp 是 Pastel＊Palettes，ppp 是 Poppin'Party。go、mygo 都是 MyGO!!!!!，英文不分大小写。", "tour"),
            HelpLine("/组建乐队 <乐队名>", "tour"),
            HelpLine("/乐队编队 1 偶像猪、天才猪、武士道猪", "tour"),
            HelpLine("/猪猪巡演 取消", "tour"),
            HelpLine("/我的猪猪乐队", "tour"),
            HelpLine("/乐队练习 猪名", "tour"),
            HelpLine("/升级器材", "tour"),
            HelpLine("/器材升级", "tour"),
            HelpLine("/器材一键满级", "tour"),
            HelpLine("/猪猪巡演 主题 星星落进练习室", "tour"),
            HelpLine("/猪猪巡演 排练", "tour"),
            HelpLine("/猪猪巡演 出发；/巡演继续；/巡演一键", "tour"),
            HelpLine("/巡演游记 [页码|巡演编号]；/巡演游记 收藏 1", "tour"),
            HelpLine("/巡演联演 @成员；/巡演联演 接受", "tour"),
            HelpLine("三站各有同一团至少 3 位不同成员，总评 A 及以上，之后 /抓猪 可额外遇见 SP。", "catch"),
            HelpLine("/猪猪巡演 帮助", "tour"),
        ),
        (
            "指定乐队优先上齐五位空闲成员，同一角色只选一只。收藏猪也能上场，不会被消耗。",
            "配队和自动配队只存同团阵容，不扣档期。没有乐队档案时会用所选乐队建立第一支乐队。",
            "每套阵容 3 至 5 只，最多保存 3 套。手动编队可以混团，卡片上的团名跟随角色。",
            "升级器材和器材升级都升一级，一键满级只收剩余等级的猪币。预览后 2 分钟内发 /猪猪巡演 确认。",
            "练习花猪币，排练只看预估，不发奖励。付费或变更操作先预览再确认。",
            "同一只本团 SP 跑完三站，每站同团至少3位不同成员，每团每周再送一份甜品，周一零点刷新。",
            f"{TOUR_TICKET_RULE}。联演邀请5分钟有效，双方各消耗一张。",
            "三站完成后结算整趟奖励；乐队成员及培养猪有独立保护，处置前需移出阵容并解除保护。",
        ),
        ("器材", "SP", "派遣", "奖励", "成就"),
        "tour",
    ),
    "器材": HelpTopic(
        (
            HelpLine("/我的猪猪乐队 器材", "tour"),
            HelpLine("/升级器材", "tour"),
            HelpLine("/器材升级", "tour"),
            HelpLine("/器材一键满级", "tour"),
            HelpLine("/猪猪巡演 确认", "tour"),
            HelpLine("/猪猪巡演 取消", "tour"),
        ),
        (
            "先查看当前等级。升一级用 /升级器材 或 /器材升级，选一条即可。",
            "也可发 /猪猪巡演 器材升级，旧写法 /我的猪猪乐队 器材 升级 继续有效。",
            f"升到 1 至 {len(_EQUIPMENT_PRICES)} 级依次花费 {'、'.join(map(str, _EQUIPMENT_PRICES))} 猪币。",
            f"一键满级从 0 级起共 {sum(_EQUIPMENT_PRICES)} 猪币，已升级只扣剩余等级的总额。",
            "预览不扣款。核对后 2 分钟内发 /猪猪巡演 确认，放弃可发 /猪猪巡演 取消。",
            "舞台器材只影响巡演评分，升级不消耗档期、猪猪或道具。",
        ),
        ("巡演", "SP"),
        "tour",
    ),
    "对战": HelpTopic(
        (
            HelpLine("/战斗猪 设置 <战斗猪名>（含三月七猪、空白缪缪流形猪；全部名单见 /战斗猪 帮助）", "battle"),
            HelpLine("/战斗猪 确认；/战斗猪 取消", "battle"),
            HelpLine("/战斗猪；/战斗猪 强化", "battle"),
            HelpLine("/比划比划 @成员；/比划比划 接受", "battle"),
            HelpLine("/比划比划 自动 @成员（仅本局临时选猪，不使用器具和券，对方接受才开战）", "battle"),
            HelpLine("/比划比划 拒绝；/比划比划 取消", "battle"),
            HelpLine("/出招数 → /出招（双方完成后立即结算并展示完整招式）", "battle"),
            HelpLine("/对战状态；/对战记录 [页码]", "battle"),
            HelpLine("/战斗猪 轮盘 <战斗猪名>", "battle"),
            HelpLine("/战利品抓猪", "loot"),
            HelpLine("/战斗猪 帮助（轮盘、器具、认输与解除保护）", "battle"),
        ),
        (
            "常规邀请：双方先设置战斗猪，设置与强化等需2分钟内确认；每天可主动2场、应战2场，接受才扣。",
            "强化只需猪币。+1至+5分别为300、800、2000、4500、9000，已选训练热身券最多抵300。",
            "邀请5分钟有效，每群同时一场；开战后10分钟无有效行动自动无奖励结束。",
            "每轮按完整权重抽胜负。常规净增折半向上取整，基础5不折半，洛璃c的临时加减不继承。",
            "数值招式每级有1点等级奖励，部分技能另有成长。用 /战斗猪 轮盘 猪名 看本级效果。",
            HelpLine("自然力竭的败者额外3次战利品抓猪，猪归胜者；基础五星30%、六星15%，只受败者永久加成。", "loot"),
            HelpLine("战利品不占普通额度、未使用次数跨日保留；认输不发。", "loot"),
            "五条猪的苍或苍拳与赫各命中一次，下一发茈额外+32，命中且本轮获胜可加重伤势。单色保留至下轮末，合流只存一份。",
            "领域、无下限、数值无效、形态切换与专属战斗机制均在回合结算图中展示。",
            "战斗招式不触发日常群术式。",
        ),
        ("派遣", "奖励", "术式"),
        "battle",
    ),
    "术式": HelpTopic(
        (
            HelpLine("/领域展开 伏魔御厨子", "cook"),
            HelpLine("/术式顺转 苍；/术式反转 赫", "cook"),
            HelpLine("/虚式 茈", "cook"),
            HelpLine("/转轮盘", "eat"),
            HelpLine("/重置额度", "catch"),
        ),
        (
            HelpLine("先吃对应专属菜获得使用机会，再发动指令；同群同时只运行一种群术式。", "cook"),
            HelpLine("伏魔御厨子作用于接下来全群10次成功抓猪，自动做菜；通常发动者与抓获者各得一份。", "cook"),
            HelpLine("苍将全群接下来5次抓获归发动者；赫将接下来5次抓获随机分配给群友。", "cook"),
            HelpLine("已满足苍、赫的使用条件后可发动茈，随机获得5只六星猪；战斗盘里的同名招式不算。", "cook"),
            HelpLine("猪保千猪排轮盘给3次转盘机会，用转轮盘指令逐次抽取；回执会列出奖项和剩余机会。", "eat"),
            HelpLine("糖醋排骨先给一次重置额度机会，执行后才发全群专属额度及奖励，不是吃下即重置。", "catch"),
            "群加成卡优先显示发动者昵称；剩余次数、期限和本次结果以回执为准。",
        ),
        ("做菜", "叠加"),
    ),
    "叠加": HelpTopic(
        (),
        (
            "普通抓猪：概率、体型、复制、奖励按效果分组；不同组可叠加，同组按使用顺序先用最早兼容项。",
            "一份菜可占多组，如黑猪麻汤圆同时占概率和体型组；不是每份菜都能同时生效。",
            "抓猪与做菜各能安排一种道具队列；同槽新安排替换旧安排，不把两种道具混用。",
            "普通做菜：一个概率组、一个份量组与兼容道具可一起用，份量最多×2；多次效果逐次扣除。",
            "六星原料的基础成功10%；超级主厨香料+10点、一猪六吃+15点、猪饺最多5层各+1点。",
            "以上组合为40%；普通临时层上限50%，云冻每层另加2点、最多5层，本组合加满层云冻为50%。",
            "六星专属效果优先，忽略的普通道具或菜品保留、不消耗，留到下一次兼容操作。",
            "雾蓝键盘大福：10次专属抓猪，每次随机洗牌基础星级概率，再将4/5/6星权重×5；不叠加等级、饲料、永久或临时加成。",
            "糖醋排骨、猪鼻蛋包饭的普通全群倍率是明确例外，可叠加普通道具和非六星菜，同类倍率取较强项。",
            "流形水镜冻在次日同一抓猪时段刷新时到期；更新前的剩余次数照常使用。",
            "群专属额度按注明的期限使用；不要把额外额度、全群倍率与普通时段上限当成同一个效果。",
            "月栖萤光卷：下一时段禁抓，再下一时段18次额外抓猪，高星概率×3.5；商城道具8.8折，可叠加临时菜品与道具，永久提升除外。",
            "粉蓝四叶草冰糕：先抓完7次专属抓猪，再以累计星数每星+1点做一次六星菜；前两轮成功各奖励3次抓猪与7道菜，抓完奖励次数才解锁下轮做菜，失败或第3轮后结束。",
            "彩彩慕斯：下一次六星做菜成功额外同款一份，可与概率菜并用；失败保留，单独持有可批量做菜。",
            "有六星做菜加成待用时不能批量做菜；普通道具与非六星菜可以批量，逐项计算顺序与剩余。",
            "群术式接管抓获时，普通复制效果延后，不额外复制术式产物；战利品抓猪走独立规则。",
            "撅撅猪派已满永久5层后再吃：本周基础额度+1、12222币和编号修改券；达到满层当次不额外领。",
            "达妮娅泡泡云冻已满永久层后再吃：22222币和猪猪自选券；旧菜实例以其效果详情为准。",
            "判定以实际结果卡的最终概率为准；未完成的操作不扣效果，已结算但未出高品质不等于操作失败。",
        ),
        ("道具", "奖励", "批量"),
        "gameplay",
    ),
    "百科": HelpTopic(
        (
            HelpLine("/猪猪百科 日菜", "catalog"),
            HelpLine("/猪猪百科 ksm", "catalog"),
            HelpLine("/猪猪百科 Kasumi", "catalog"),
            HelpLine("/猪猪百科 报时猪", "catalog"),
            HelpLine("/猪猪百科 pp", "catalog"),
            HelpLine("/猪猪图鉴 未收集", "catalog"),
            HelpLine("/猪猪图鉴 奇镜", "catalog"),
            HelpLine("/猪猪图鉴 SP", "catalog"),
            HelpLine("/猪猪图鉴 第1页", "catalog"),
        ),
        (
            "可查猪名、角色名、常见昵称或罗马音。ksm 和 Kasumi 都指户山香澄。查彩团用 pp，查香团用 ppp。",
            "同一角色可能有多款猪。想看某一款就发完整猪名。没收集的公开猪会显示自己的剪影、问号和获取条件。",
            "图鉴记录收集经历。已转手的猪仍在图鉴里，当前持有的猪才可以展示。",
        ),
        ("奇镜", "SP", "背包", "展示"), "catalog",
    ),
    "奇镜": HelpTopic(
        (
            HelpLine("/猪猪图鉴 奇镜", "catalog"),
            HelpLine("/抓猪状态", "profile"),
            HelpLine("/抓猪", "catch"),
            HelpLine("/展示猪猪 爱丽丝猪#00000001", "replay"),
            HelpLine("/设置展示 猪猪 报时猪", "showcase"),
            HelpLine("/猪猪成就 奇镜", "achievements"),
            HelpLine("/佩戴成就 爱丽丝猪", "sp_outfit"),
            HelpLine("/佩戴成就 报时猪", "sp_outfit"),
            HelpLine("/抓猪帮助 装扮", "sp_outfit"),
            HelpLine("/猪猪百科 爱丽丝猪", "catalog"),
            HelpLine("/吃菜 存档点苏打冻", "eat"),
            HelpLine("/美食背包 藏品", "food_inventory"),
            HelpLine("/抓猪 雷晶猪", "catch"),
            HelpLine("/抓猪 雾芽猪", "catch"),
            HelpLine("/猪猪派遣 自动 回声矿洞", "dispatch"),
            HelpLine("/猪猪派遣 确认", "dispatch"),
            HelpLine("/派遣背包", "dispatch"),
        ),
        (
            HelpLine("爱丽丝猪、报时猪限亲自抓到或猪管发放解锁套装。", "sp_outfit"),
            "全群天气按北京时间 0、9、12、19 点轮换。",
            "每档 10% 开萝莉奇镜 60 分钟，新猪均为小体型。",
            "镜中普通六星有 10% 是爱丽丝猪，抓到送藏品美食苏打冻。",
            "苏打冻开镜 30 分钟，占比升至 30%，总六星率不变，不叠加。",
            "报时猪只在 09:47、21:47 各出现一分钟，优先于雷雨的雷晶猪和雾天的雾芽猪。",
            HelpLine("这三款额外出现率 0.03%，自动用 1 件线索升至 0.15%。", "catch"),
            HelpLine("点名用 1 件线索，没中也消耗。天气不符为 0.08%，报时猪限时。", "catch"),
            *(HelpLine(f"{s.name} · {s.route}带回{s.clue}", "dispatch") for s in CLUE_MIRRORS.values()),
            HelpLine(
                f"派遣每满 4 小时得 1 件，召回不送。每种最多存 {CLUE_CAP} 件，"
                f"每人每群每天最多用 {DAILY_CLUE_LIMIT} 件。",
                "dispatch",
            ),
        ),
        ("派遣", "百科", "展示", "改号"), "mirror",
    ),
    "SP": HelpTopic(
        (
            HelpLine("/猪猪图鉴 SP", "catalog"),
            HelpLine("/猪猪巡演 自动 go", "tour"),
            HelpLine("/猪猪巡演 确认", "tour"),
            HelpLine("/抓猪", "tour_catch"),
            HelpLine("/猪猪成就 SP乐队", "achievements"),
        ),
        (
            HelpLine(f"go 是 MyGO!!!!!，可换成要巡演的团名。{TOUR_TICKET_RULE}。", "tour"),
            HelpLine(
                "三站各有同一团至少 3 位不同成员，总评 A 及以上得 5 次邂逅机会。"
                "每人每群最多存 35 次，跨天保留。", "tour",
            ),
            HelpLine("普通抓猪成功时使用一次机会，单独抽取 SP。原来的猪仍归你，普通保底不变。", "tour_catch"),
            HelpLine(
                "3 至 4 人每次 0.1%。三站均有 5 人，A、S、SS 分别为 0.2%、0.3%、0.5%。"
                "隐藏安可批次每次 2%。", "tour",
            ),
            "首获解锁舞台套装、藏品美食和巡演加成。SP 自动收藏，能上台，不能做菜。",
            HelpLine("同一只 SP 跑满本团三站，每站至少 3 位本团不同成员，每周可再得一份该团甜品。", "tour"),
        ),
        ("巡演", "展示", "装扮", "改号"), "sp",
    ),
    "展示": HelpTopic(
        (
            HelpLine("【发到群里 · 特殊猪重播登场】", "replay"),
            HelpLine("/展示猪猪 报时猪", "replay"),
            HelpLine("/展示猪猪 落日", "replay"),
            HelpLine("/展示猪猪 00000001", "replay"),
            HelpLine("/展示猪猪 落日#00000001", "replay"),
            HelpLine("【放进个人档案】", "showcase"),
            HelpLine("/设置展示 猪猪 落日#00000001", "showcase"),
            HelpLine("/设置展示 美食 猪饭", "showcase"),
            HelpLine("/抓猪状态", "profile"),
            HelpLine("/设置展示 猪猪 取消", "showcase"),
            HelpLine("/设置展示 美食 取消", "showcase"),
        ),
        (
            HelpLine("从 /猪猪背包 找到自己的猪。也可用 /猪猪展示 重播，不消耗猪，不重复发奖励。", "replay"),
            "SP·绯红落日猪可简称落日。猪猪、美食可用全名、唯一简称或 8 位编号。",
            "有收藏号的猪只显示收藏号。不同款可以重号，用 落日#00000001 指定你要的那只。",
            "档案里的展示柜会显示图片，猪猪、美食各一格。只填全名选同名中价值最高的一件，收藏中的也能展示。",
        ),
        ("装扮", "背包", "改号", "排行"), "showcase",
    ),
    "装扮": HelpTopic(
        (
            HelpLine("/猪猪成就 指引", "achievements"),
            HelpLine("/猪猪成就 装扮", "achievements"),
            HelpLine("/佩戴成就 安可·迷星企鹅", "sp_outfit"),
            HelpLine("/佩戴成就 爱丽丝猪", "sp_outfit"),
            HelpLine("/佩戴成就 报时猪", "sp_outfit"),
            HelpLine("/成就徽章 1 光之剑", "sp_outfit"),
            HelpLine("/主题背景", "sp_outfit"),
            HelpLine("/主题背景 经典", "sp_outfit"),
            HelpLine("/主题背景 舞台", "sp_outfit"),
            HelpLine("/主题背景 自动", "sp_outfit"),
            HelpLine("/佩戴成就 抓猪冲刺！！！", "weekly"),
            HelpLine("/成就徽章", "outfit"),
            HelpLine("/成就徽章 1 <徽章名或ID>", "outfit"),
            HelpLine("/成就徽章 卸下 1", "outfit"),
            HelpLine("/抓猪状态", "profile"),
            HelpLine("/取消佩戴成就", "outfit"),
        ),
        (
            "奇镜可用猪名或成就名，例如 /佩戴成就 冒险，从一小步开始。卸下后保留收藏和加成。",
            HelpLine("首获不会自动换装。佩戴成就可换上称号、首格铭牌、边框和主题背景。", "sp_outfit"),
            HelpLine("发 /主题背景 预览。自动模式日常用经典，档案和稀有猪展示用舞台。各群单独保存。", "sp_outfit"),
            "只换铭牌用成就徽章指令，指定位置和徽章名。获得三格展示架后可使用第 2、3 格。",
        ),
        ("展示", "成就", "SP", "周榜"), "outfit",
    ),
    "改号": HelpTopic(
        (
            HelpLine("/猪猪背包 六星", "inventory"),
            HelpLine("/道具背包"),
            HelpLine("【SP 和奇镜猪 · 改收藏号】"),
            HelpLine("/重铸编号 收藏号 落日#00000001 947"),
            HelpLine("【普通猪和美食 · 改短编号】"),
            HelpLine("/重铸编号 猪猪 AB12CD34 DC43BA21"),
            HelpLine("/重铸编号 美食 AB12CD34 DC43BA21"),
        ),
        (
            "落日示例把 SP·绯红落日猪的收藏号从 00000001 改成 00000947。把简称和号码换成自己的。",
            "SP 和奇镜猪按群、按款从 00000001 排号，转手保留。不同款可能重号，请用简称#收藏号。",
            "给普通猪或美食改号时，把 AB12CD34 换成原编号，新编号填 4 至 16 位字母或数字。",
            "改号成功立即消耗一张编号修改券。同群同款用过的收藏号不能再用，冲突不扣券。",
        ),
        ("展示", "背包", "道具", "奖励"),
    ),
}

HELP_TOPICS = tuple(_TOPICS)

_TOPIC_ALIASES = {
    "新手": "快捷",
    "入门": "快捷",
    "额度": "抓猪",
    "奇镜猪": "奇镜",
    "天气": "奇镜",
    "探索": "派遣",
    "线索": "奇镜",
    "SP乐队": "SP",
    "安可": "SP",
    "重播": "展示",
    "展示位": "展示",
    "主题": "装扮",
    "背景": "装扮",
    "主题背景": "装扮",
    "称号": "装扮",
    "铭牌": "装扮",
    "牌子": "装扮",
    "边框": "装扮",
    "编号": "改号",
    "简称": "背包",
    "角色": "百科",
    "昵称": "百科",
    "罗马音": "百科",
    "收藏号": "改号",
    "仓库": "背包",
    "图鉴": "背包",
    "经济": "商城",
    "商店": "商城",
    "美食": "做菜",
    "吃菜": "做菜",
    "赠送": "交易",
    "周冲榜": "周榜",
    "活动": "周榜",
    "乐队": "巡演",
    "配队": "巡演",
    "乐队简称": "巡演",
    "舞台器材": "器材",
    "战斗": "对战",
    "券": "奖励",
    "加成": "叠加",
}
_INDEX_ALIASES = {"", "全部", "目录", "首页", "帮助", "抓猪帮助", "/抓猪帮助"}


def _gates(settings: PigCatcherConfig) -> dict[str, bool]:
    features = settings.features
    return {
        "always": True,
        "birthday": features.band_birthdays_enabled,
        "catch": features.catching_enabled,
        "profile": features.profile_enabled,
        "inventory": features.inventory_enabled,
        "food_inventory": features.food_inventory_enabled,
        "catalog": features.catalog_enabled,
        "food_catalog": features.food_catalog_enabled,
        "items": features.items_enabled,
        "cook": features.cooking_enabled,
        "eat": features.eating_enabled,
        "store": features.store_enabled,
        "sell": features.selling_enabled,
        "ledger": features.ledger_enabled,
        "gift": settings.trading.gift_enabled,
        "packets": features.red_packets_enabled,
        "trade": settings.trading.trade_enabled,
        "showcase": features.showcase_enabled,
        "replay": features.showcase_enabled and features.inventory_enabled,
        "tour_catch": features.tour_enabled and features.catching_enabled,
        "sp_outfit": features.achievements_enabled or features.tour_enabled,
        "outfit": features.achievements_enabled or features.weekly_competitions_enabled or features.tour_enabled,
        "mirror": features.catalog_enabled or features.catching_enabled or features.dispatch_enabled,
        "sp": features.catalog_enabled or features.tour_enabled,
        "ranking": features.ranking_enabled,
        "records": features.records_enabled,
        "achievements": features.achievements_enabled,
        "weekly": features.weekly_competitions_enabled,
        "cosmetics": features.achievements_enabled or features.weekly_competitions_enabled,
        "dispatch": features.dispatch_enabled,
        "tour": features.tour_enabled,
        "battle": features.battle_enabled,
        "dispatch_store": features.store_enabled and features.dispatch_enabled,
        "tour_store": features.store_enabled and features.tour_enabled,
        "battle_store": features.store_enabled and features.battle_enabled,
        "feature_store": features.store_enabled
        and (features.dispatch_enabled or features.tour_enabled or features.battle_enabled),
        "loot": features.battle_enabled and features.catching_enabled,
        "batch": features.selling_enabled or features.cooking_enabled,
        "gameplay": features.catching_enabled or features.cooking_enabled or features.eating_enabled,
    }


def _available(topic: HelpTopic, gates: dict[str, bool]) -> bool:
    return gates[topic.gate] if topic.gate else any(gates[line.gate] for line in topic.commands)


def _visible_notes(topic: HelpTopic, gates: dict[str, bool]) -> list[str]:
    return [
        note.text if isinstance(note, HelpLine) else note
        for note in topic.notes
        if not isinstance(note, HelpLine) or gates[note.gate]
    ]


_DIRECTORY = (
    ("日常", ("抓猪", "背包", "做菜", "批量", "商城")),
    ("收集", ("百科", "奇镜", "SP", "派遣", "巡演", "器材")),
    ("个性", ("展示", "装扮", "改号", "成就", "奖励")),
    ("群友", ("对战", "交易", "红包", "排行", "周榜")),
    ("效果", ("道具", "术式", "叠加")),
)


def _index(gates: dict[str, bool]) -> str:
    entries = (
        HelpLine("/抓猪　抓一只猪", "catch"),
        HelpLine("/生日　看寿星、生日礼物和下次生日", "birthday"),
        HelpLine("/抓猪状态　看额度、天气和档案", "profile"),
        HelpLine("/猪猪背包　查猪名和编号", "inventory"),
        HelpLine("/猪猪图鉴 奇镜　看出没条件", "catalog"),
        HelpLine("/猪猪百科 日菜　查角色和获取方式", "catalog"),
        HelpLine("/做菜 猪名　选猪做菜", "cook"),
        HelpLine("/吃菜 菜名　使用美食效果", "eat"),
        HelpLine("/美食背包　查菜名和编号", "food_inventory"),
        HelpLine("/猪猪商城　买道具、升级", "store"),
    )
    lines = ["【抓猪帮助·主菜单】", *(line.text for line in entries if gates[line.gate])]
    lines.extend(("", "【按玩法查】输入 /抓猪帮助 功能名"))
    for group, topics in _DIRECTORY:
        names = [name for name in topics if _available(_TOPICS[name], gates)]
        if names:
            lines.append(group + "　" + " · ".join(names))
    lines.extend(("", "/抓猪帮助 新手　常用指令和操作顺序"))
    if gates["showcase"]:
        lines.append("/抓猪帮助 展示　" + ("重播演出、设置展示位" if gates["replay"] else "设置展示位"))
    if gates["inventory"]:
        lines.append("/抓猪帮助 /猪猪背包　也能直接查指令")
    lines.append("猪名、菜名可用唯一简称或 8 位编号。重号时用简称#编号。")
    lines.append("方括号内可省略，尖括号内需替换。")
    return "\n".join(lines)


def _configured_notes(topic: str, settings: PigCatcherConfig, gates: dict[str, bool]) -> list[str]:
    if topic == "SP" and not gates["tour"]:
        return ["巡演暂未开启，已获得的 SP 收藏和邂逅机会保留。"]
    if topic == "抓猪" and gates["catch"]:
        catching = settings.catching
        hours = "、".join(f"{hour:02d}:00" for hour in catching.quota_refresh_hours)
        timezone = catching.daily_reset_timezone
        zone = "北京时间" if timezone == "Asia/Shanghai" else timezone
        return [
            f"当前配置：基础每时段{catching.daily_limit}次，冷却{catching.cooldown_seconds:g}秒。",
            f"刷新时间：{zone} {hours}；实际额外额度以自己的结果卡为准。",
        ]
    if topic == "做菜" and gates["cook"]:
        return [f"当前做菜冷却：{settings.cooking.cook_cooldown_seconds:g}秒。"]
    if topic == "商城" and gates["store"]:
        economy = settings.economy
        prices = [
            "【当前升级价格·逐级猪币】",
            "猪饲料：" + " / ".join(map(str, economy.feed_upgrade_prices)),
            "厨具：" + " / ".join(map(str, economy.cookware_upgrade_prices)),
            "【当前道具·猪币/件】",
        ]
        prices.extend(f"{item.display_name} {item.price}：{item.effect_summary}" for item in ITEM_DEFINITIONS)
        enabled_feature_gates = {
            "派遣": gates["dispatch_store"],
            "巡演": gates["tour_store"],
            "对战": gates["battle_store"],
        }
        for system, label in FEATURE_SHOP_SYSTEM_LABELS.items():
            if not enabled_feature_gates[label]:
                continue
            prices.append(f"【{label}独立商城·猪币/件】")
            prices.extend(
                f"{product.display_name} {product.unit_price}：{product.effect_summary}"
                for product in FEATURE_SHOP_PRODUCTS
                if product.system is system
            )
        return prices
    if topic == "交易" and gates["trade"]:
        trading = settings.trading
        return [f"当前交易邀请{trading.offer_expiry_minutes:g}分钟过期；单笔最高{trading.max_trade_price}猪币。"]
    return []


def _command_topic(query: str, gates: dict[str, bool]) -> str | None:
    """只按公开帮助里存在的完整命令检索，不执行、不猜测消耗类指令。"""
    if not query or len(query) > 32 or not query.isalnum():
        return None
    query = {"抓猪档案": "抓猪状态", "抓猪详情": "猪猪详情", "猪猪展示": "展示猪猪"}.get(query, query)
    # 操作例子也会出现在其他专题中，优先返回该指令自己的用法。
    preferred = {
        "猪猪百科": "百科", "猪猪图鉴": "百科",
        "展示猪猪": "展示", "设置展示": "展示",
        "佩戴成就": "装扮", "主题背景": "装扮", "取消佩戴成就": "装扮", "成就徽章": "装扮",
        "重铸编号": "改号", "猪猪派遣": "派遣", "派遣背包": "派遣",
        "猪猪巡演": "巡演", "猪猪成就": "成就",
        "升级器材": "器材", "器材升级": "器材", "器材一键满级": "器材",
    }.get(query)
    topics = ((preferred, _TOPICS[preferred]),) if preferred else _TOPICS.items()
    for name, topic in topics:
        if not _available(topic, gates):
            continue
        for line in topic.commands:
            if gates[line.gate] and query in re.findall(r"/([^\W_]+)", line.text):
                return name
    return None


def format_help(topic: str = "", *, settings: PigCatcherConfig | None = None) -> str:
    """生成当前配置下的公开帮助，未知主题与“全部”也不会刷出全量指令。"""

    effective = settings if settings is not None else PigCatcherConfig()
    gates = _gates(effective)
    # 仅显示一个短而安全的提示，不能反射无限长度文本或群通知标记。
    normalized = str(topic or "").strip()
    normalized = re.sub(r"^sp(?=乐队$|$)", "SP", normalized, flags=re.IGNORECASE)
    normalized = _TOPIC_ALIASES.get(normalized, normalized)
    if re.fullmatch(r"/?生日(?:图鉴|历(?:[0-9]{1,2}月?)?)?", normalized):
        if not gates["birthday"]:
            return "【抓猪帮助·生日】\n本群暂未开启乐队生日祭。\n/抓猪帮助"
        return "\n".join((
            "【抓猪帮助·生日】",
            "/生日　查看寿星和下次生日",
            "/生日历 [月份]　查看本月或指定月份",
            "/生日图鉴　本群收到的生日赠礼",
            "零点送寿星猪和蛋糕，当天加入也有份。例：/吃菜 彩彩生日蛋糕",
            "/吃菜 生日蛋糕　每份 10 次 SP 邂逅，每次 2%，吃完保留藏品。",
            "成功抓猪优先用生日机会，不占 35 次巡演储备。",
            "/抓猪帮助",
        ))
    if normalized == "快捷":
        actions = (
            ("catch", "/抓猪"),
            ("inventory", "/猪猪背包"),
            ("profile", "/抓猪状态"),
            ("catalog", "/猪猪百科 日菜"),
            ("replay", "/展示猪猪 猪名"),
            ("showcase", "/设置展示 猪猪 猪名"),
            ("cook", "/做菜 猪名"),
            ("eat", "/吃菜 菜名"),
            ("dispatch", "/猪猪派遣 自动 青草近郊 → /猪猪派遣 确认"),
            ("tour", "/猪猪巡演 自动 → /猪猪巡演 确认"),
            ("battle", "/战斗猪 强化 → /战斗猪 确认"),
            ("battle", "/比划比划 自动 @成员 → 对方发 /比划比划 接受"),
            ("battle", "/出招数 → /出招"),
            ("always", "/道具背包"),
        )
        return "\n".join([
            "【抓猪帮助·快捷】",
            "每行选一个玩法，箭头两边分开发。猪名和菜名换成自己的全名、唯一简称或 8 位编号。",
            "SP·绯红落日猪可简称落日。收藏号重号时用 落日#00000001。",
            *(line for gate, line in actions if gates[gate]),
            "方括号内可省略，尖括号内换成实际内容，发送时去掉括号。",
            "/抓猪帮助",
        ])
    if normalized in _INDEX_ALIASES:
        return _index(gates)
    if normalized not in _TOPICS:
        command = normalized.removeprefix("/")
        normalized = _command_topic(command, gates) or normalized
    definition = _TOPICS.get(normalized)
    if definition is None:
        # 未知指令不把来路不明的斜杠指令原样贴回群聊。
        label = "".join(char for char in normalized[:32] if char.isprintable()).replace("/", "／")
        label = label.translate(str.maketrans({"@": "＠", "[": "［", "]": "］", "<": "＜", ">": "＞"}))
        suffix = "…" if len(normalized) > 32 else ""
        return f"未知帮助主题：{label}{suffix}\n\n{_index(gates)}"
    if not _available(definition, gates):
        return f"【抓猪帮助·{normalized}】\n该功能当前未启用。\n返回主菜单：/抓猪帮助"

    lines = [f"【抓猪帮助·{normalized}】"]
    lines.extend(line.text for line in definition.commands if gates[line.gate])
    lines.extend(("", "【规则与提示】", *_visible_notes(definition, gates)))
    configured = _configured_notes(normalized, effective, gates)
    if configured:
        lines.extend(("", *configured))
    related = [name for name in definition.related if _available(_TOPICS[name], gates)]
    if related:
        lines.extend(("", "相关：" + "；".join(f"/抓猪帮助 {name}" for name in related)))
    lines.append("返回主菜单：/抓猪帮助")
    return "\n".join(lines)
