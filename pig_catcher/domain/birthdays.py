"""按人物身份登记生日，角色换装、别名和舞台形态不额外发奖。"""

from dataclasses import dataclass
from datetime import date

from .tour_catalog import CHARACTERS


@dataclass(frozen=True, slots=True)
class Birthday:
    identity: str
    character: str
    band: str
    pig_name: str
    template_id: str
    food_id: str
    food_name: str  # 沿用已发蛋糕的存档名，不能改写历史快照。
    nickname: str
    month: int
    day: int

    @property
    def cake_name(self) -> str:
        return self.nickname + "生日蛋糕"


# 按巡演主形态登记。月日、甜品名和资料出处见 docs/乐队生日祭.md。
_BIRTHDAY_LIST = """
kasumi 0714 香澄 星愿草莓
tae 1204 多惠 兔耳香草
rimi 0323 里美 双重巧心
saya 0519 沙绫 蜜糖面包
arisa 1027 有咲 琴键栗子
ran 0410 兰 夕阳红莓
moca 0903 摩卡 摩卡云朵
himari 1023 绯玛丽 绯樱果冻
tomoe 0415 巴 太鼓焦糖
tsugumi 0107 鸫 羽泽咖啡
aya 1227 彩彩 彩色应援
hina 0320 日菜 噜噜汽水
chisato 0406 千圣 千层白桃
maya 1103 麻弥 薄荷鼓点
eve 0627 伊芙 樱雪和风
yukina 1026 友希那 苍蓝蔷薇
sayo 0320 纱夜 雨夜星弦
lisa 0825 莉莎 红茶曲奇
ako 0703 亚子 暗夜魔法
rinko 1017 燐子 白金琴音
kokoro 0808 心 笑颜太阳
kaoru 0228 熏 假面玫瑰
hagumi 0730 育美 橘子元气
kanon 0511 花音 水母泡泡
misaki 1001 美咲 熊熊棉花
mashiro 0219 真白 蝶梦奶霜
toko 1216 透子 流光蜜桃
nanami 0616 七深 七彩画布
tsukushi 0915 筑紫 榛果小鼓
rui 1119 瑠唯 月光提琴
layer 0113 LAYER 夜色红丝绒
lock 0717 LOCK 吉他柠檬
masking 0512 MASKING 闪电奶酪
pareo 0325 PAREO 霓虹糖果
chu2 1207 CHU² 电音巧克力
tomori 1122 灯 星空企鹅
anon 0908 爱音 粉色拨片
rana 0222 乐奈 抹茶猫爪
soyo 0527 素世 伯爵奶茶
taki 0809 立希 立夏鼓声
sakiko 0214 祥子 忘却八音盒
uika 0626 初华 初夏星光
umiri 0407 海铃 深海盐花
mutsumi 0114 睦 月影青瓜
nyamu 0601 若麦 喵喵镜头
arale 0816 阿拉蕾 漫画蜜瓜
nonoka 0417 野乃花 春日杏仁
ritsu 0207 律 律动蓝莓
miyako 0919 都子 梦境彩铅
yuno 1104 由乃 宇宙星糖
hotaru 0312 萤 萤光琴房
natsume 0330 枣 枣香春风
nagi 1210 凪 凪色雪糖
mahoro 0716 茉幌 夏日快门
houka 1024 朋花 花火鼓点
raika 0728 蕾叶 盛夏本垒
miku 1004 心玖 秋果塔塔
yomogi 0506 蓬咲 勇气青团
chieri 0402 千樱梨 樱花扩音
shizuku 0305 宁月 冰雪糖霜
"""
_OTHER = {
    "hotaru": ("汐见萤", "萤光猪"), "natsume": ("伊泽枣", "枣枣猪"),
    "nagi": ("琴平凪", "凪糖猪"), "mahoro": ("滨崎茉幌", "快门猪"), "houka": ("和泉朋花", "花鼓猪"),
    "raika": ("须贺蕾叶", "本垒猪"), "miku": ("马桥心玖", "果塔猪"), "yomogi": ("矢仓蓬咲", "壮胆猪"),
    "chieri": ("梅里千樱梨", "大嗓猪"), "shizuku": ("四宫宁月", "冰棒猪"),
}


def _load() -> dict[str, Birthday]:
    primary = {}
    for template, member in CHARACTERS.items():
        if template.startswith("pig-bandori-"):
            primary.setdefault(member.identity, (member.character, member.name, member.band, template))
    for key, (character, name) in _OTHER.items():
        band = "millsage" if key in {"hotaru", "natsume", "nagi", "mahoro", "houka"} else "ikka-dumb-rock"
        primary[key] = (character, name, band, f"pig-bandori-{band}-{key}")
    result = {}
    for row in _BIRTHDAY_LIST.strip().splitlines():
        key, mmdd, nickname, food = row.split()
        character, name, band, template = primary[key]
        month, day = int(mmdd[:2]), int(mmdd[2:])
        date(2000, month, day)
        if key in result:
            raise ValueError("重复的乐队生日")
        result[key] = Birthday(key, character, band, name, template, f"food-birthday-{key}",
                               food + "生日蛋糕", nickname, month, day)
    if result.keys() != primary.keys() or len(result) != 60:
        raise ValueError("生日表与现有乐队成员不一致")
    return result


BIRTHDAYS = _load()
BIRTHDAY_FOODS = {b.food_id: b for b in BIRTHDAYS.values()}
_CAKES = {b.cake_name.casefold(): b for b in BIRTHDAYS.values()}
if len(_CAKES) != len(BIRTHDAYS):
    raise ValueError("生日蛋糕简称重复")


def cake_by_name(name: str) -> Birthday | None:
    return _CAKES.get(name.casefold().replace("chu2", "chu²"))


def birthdays_on(day: date) -> tuple[Birthday, ...]:
    return tuple(b for b in BIRTHDAYS.values() if (b.month, b.day) == (day.month, day.day))
