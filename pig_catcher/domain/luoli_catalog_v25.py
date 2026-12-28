"""Battle25：洛璃c保留连携特色，降低资源产量并补偿直接数值。"""


def build_moves(move):
    specs = (
        ("soba", "荞麦面", 42, 0, 10000, 0,
         "给对方1张账单；与抹茶芭菲连携，额外获得1根黄瓜、给对方1张账单（两道菜合计每回合一次）。"),
        ("parfait", "抹茶芭菲", 36, 0, 10000, 0,
         "给对方2张账单；与荞麦面连携，额外获得1根黄瓜、给对方1张账单（两道菜合计每回合一次）。"),
        ("with-cat", "和猫一起", 0, 0, 10000, 2,
         "再抽2次；本回合每次生成账单额外+1张，此加成不能叠层。"),
        ("mutsumi", "吃小睦", 26, 26, 10000, 0,
         "获得2根黄瓜；本回合吃过抹茶芭菲或荞麦面，再给对方1张账单。"),
        ("sleep", "睡觉", 0, 0, 10000, 0,
         "领域命中：本回合胜率权重获取及重伤、力竭权重减半；下回合再抽1次，胜率权重获取、黄瓜和账单生成翻倍，且不能抽到睡觉。"),
        ("mutsumi-moko", "小睦和小墨", 0, 0, 9000, 2,
         "再抽2次；结算时仅翻倍本回合新获得的黄瓜，每回合最多翻倍一次；上回合黄瓜不参与。"),
        ("live", "live", 45, 45, 8000, 0,
         "获得3根黄瓜并给对方3张账单；本回合触发过吃小睦，再获得1根黄瓜。"),
        ("pet-cat", "撸猫猫", 0, 0, 5000, 0,
         "每回合仅一次：获得1层心音，给对方1层猫毛过敏；不能延长黄瓜或账单期限。"),
    )
    return tuple(
        move(f"luoli-{slug}", name, gain, draws=draws, opponent_reduction=reduction,
             draw_weight_units=weight, tags=("luoli", "domain") if slug == "sleep" else ("luoli",),
             description=description)
        for slug, name, gain, reduction, weight, draws, description in specs
    )
