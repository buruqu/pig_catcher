"""Battle24 三月七统一主盘；不新增正式资产或战前形态。"""

MARCH_PIG_TEMPLATE_IDS = (
    "pig-g1092931381-march-seven",
    "pig-g237716658-march-seven",
    "pig-qo5e5854406d0297d6feae696a13e3a339-march-seven",
    "pig-qo9ea2810f378fbd7dc3219c56ceab3520-march-seven",
)


def build_moves(Move):
    """使用调用方的Move类型，避免目录和引擎循环导入。"""
    specs = (
        ("arrow", "极寒的弓矢", 12, 20000, "preservation", True, 0, "普通冰箭攻招。"),
        ("shield", "可爱即是正义", 4, 26000, "preservation", False, 0, "盾量+12，上限24，有效本回合及下一回合。"),
        (
            "freeze",
            "冰刻箭雨之时",
            20,
            12000,
            "preservation",
            True,
            0,
            "独立30%施加普通冻结，敌方下回合少1招；每轮最多施加一次。",
        ),
        (
            "cleanse",
            "纯洁·六相冰",
            6,
            10000,
            "preservation",
            False,
            0,
            "盾量+6；每轮解除最多一笔有来源、尚待执行的普通敌向扣招；已冻结招数不补抽。",
        ),
        ("sword", "荡涤妖邪琉璃剑", 14, 24000, "hunt", True, 0, "充能+1，上限10。"),
        (
            "tea",
            "师父，请喝茶！",
            4,
            22000,
            "hunt",
            False,
            1,
            "刷新师承至本轮及随后两轮；尚未领取师承额外招时立即补抽1招；有效轮开场+1，两阶段每轮合计最多一份。",
        ),
        (
            "hero",
            "盖世女侠三月七",
            22,
            12000,
            "hunt",
            True,
            0,
            "下一次强化剑起始5段、80%续击，最多追加3段；加成只存一份。",
        ),
        (
            "surprise",
            "惊鸿·先发剑势",
            4,
            16000,
            "hunt",
            False,
            2,
            "本轮首次合法发生立即再抽2个主盘招；每轮最多一份，重复只有基础收益。",
        ),
        ("memory", "从此岁月朦胧", 10, 20000, "memory", True, 0, "忆质+2，上限24。"),
        (
            "daylight",
            "白昼悄然离去",
            0,
            18000,
            "memory",
            False,
            0,
            "召唤/刷新长夜3轮；优先支付6盾换3忆质，否则自耗最多3当前胜权，最低保留1，实耗转忆质。",
        ),
        (
            "domain",
            "晚安，全世界无眠",
            16,
            10000,
            "memory",
            True,
            0,
            "展开至暗之谜，领域对抗基础权重3；领域成功且来源有效时刷新长夜3轮，两轮内下次爆发的基础点数提高25%；只翻倍一份仍有效正领域贡献。",
        ),
        (
            "candle",
            "烛火起·烛火熄",
            6,
            10000,
            "memory",
            False,
            0,
            "忆质+2；下一次普通忆灵援招额外+3，只存一份，实际援招时消耗。",
        ),
    )
    return tuple(
        Move(
            "march-" + key,
            name,
            gain,
            draws=draws,
            draw_weight_units=weight,
            tags=(
                "march-native",
                "march-" + category,
                *(("march-attack",) if attack else ()),
                *(("domain",) if key == "domain" else ()),
            ),
            description=description,
        )
        for key, name, gain, weight, category, attack, draws, description in specs
    )
