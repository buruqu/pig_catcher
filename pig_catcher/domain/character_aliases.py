"""角色称呼只用于查找公开形态。每次命中仍须与当前可见图鉴或本人库存求交。"""

from __future__ import annotations

import unicodedata
from collections import defaultdict

from .mirrors import MIRRORS
from .sp_bands import SP_BANDS
from .tour_catalog import CHARACTERS, MAIN_FORMS, THEME_ALIASES, THEMES_BY_ID

# 身份、罗马姓、罗马名、常用写法。猪名和 SP 关系从现有游戏目录取得。
# 只登记完整称呼，不用乐器、声优或玩家昵称猜测角色。
_NAMES = """
kasumi toyama kasumi 香澄 戸山香澄 ksm 小香澄 猫猫头
tae hanazono tae 多惠 花園たえ otae 小惠 兔子
rimi ushigome rimi 里美 牛込 牛込りみ 里美琳
saya yamabuki saya 沙绫 沙綾 山吹沙綾 saaya
arisa ichigaya arisa 有咲 市ヶ谷有咲 ars
ran mitake ran 兰 蘭 美竹蘭 小兰 兰兰
moca aoba moca 摩卡 青葉モカ moka
himari uehara himari 绯玛丽 上原ひまり hmr
tomoe udagawa tomoe 巴 巴姐
tsugumi hazawa tsugumi 鸫 鶇 羽沢つぐみ tsugu 茨菇 小鸫
aya maruyama aya 彩 小彩 彩彩
hina hikawa hina 日菜 氷川日菜
chisato shirasagi chisato 千圣 千聖 白鷺千聖 cst
maya yamato maya 麻弥 玛雅
eve wakamiya eve 伊芙 若宮イヴ
yukina minato yukina 友希那 湊友希那 ykn 企鹅
sayo hikawa sayo 纱夜 紗夜 氷川紗夜
lisa imai lisa 莉莎 今井リサ risa
ako udagawa ako 亚子 宇田川あこ
rinko shirokane rinko 燐子 磷子 rinrin
kokoro tsurumaki kokoro 心 弦巻こころ kkr
kaoru seta kaoru 熏 薰 濑田薰 瀬田薫 薰哥
hagumi kitazawa hagumi 育美 北沢はぐみ hgm
kanon matsubara kanon 花音 水母
misaki okusawa misaki 美咲 奥沢美咲 msk
mashiro kurata mashiro 真白 倉田ましろ 小白
toko kirigaya toko 透子 桐ヶ谷透子 touko
nanami hiromachi nanami 七深 広町七深
tsukushi futaba tsukushi 筑紫 二葉つくし
rui yashio rui 瑠唯
layer wakana rei 和奏瑞依 和奏レイ 瑞依
lock asahi rokka 朝日六花 六花
masking sato masuki 佐藤益木 佐藤ますき 益木
pareo nyubara reona 鳰原令王那 令王那
chu2 tamade chiyu 珠手知由 珠手ちゆ 知由 chuchu chu平方
tomori takamatsu tomori 灯 燈 高松燈 灯灯 灯宝 tomorin 企鹅
anon chihaya anon 爱音 愛音 千早愛音 小爱音 爱农
rana kaname rana 乐奈 楽奈 要楽奈 要樂奈 raana 猫猫
soyo nagasaki soyo 素世 爽世 长崎爽世 長崎素世 長崎爽世 長崎そよ soyorin
taki shiina taki 立希 rikki
sakiko togawa sakiko 祥子 小祥 豊川祥子 豐川祥子 saki oblivionis 丰川祥子/Oblivionis
uika misumi uika 初华 初華 三角初華 doloris 三角初华/Doloris
mutsumi wakaba mutsumi 睦 若葉睦 小睦 睦头
umiri yahata umiri 海铃 海鈴 八幡海鈴 timoris 海子姐 八幡海铃/Timoris
nyamu yutenji nyamu 若麦 喵梦 祐天寺若麥 祐天寺喵梦 祐天寺にゃむ amoris 祐天寺若麦/Amoris
arale nakamachi arale 阿拉蕾 仲町あられ
nonoka miyanaga nonoka 野乃花 宮永ののか nnk
ritsu minetsuki ritsu 律
miyako fuji miyako 都子
yuno sengoku yuno 由乃 千石ユノ
hotaru shiomi hotaru 汐见萤 汐見蛍 萤 蛍
natsume izawa natsume 伊泽枣 伊沢なつめ 枣 棗
nagi kotohira nagi 琴平凪 凪
mahoro hamasaki mahoro 滨崎茉幌 浜崎まほろ 茉幌
houka izumi houka 和泉朋花 朋花
raika suga raika 须贺蕾叶 須賀蕾叶 蕾叶
miku mahashi miku 马桥心玖 馬橋心玖 心玖
yomogi yakura yomogi 矢仓蓬咲 矢倉蓬咲 蓬咲
chieri umezato chieri 梅里千樱梨 梅里ちえり 千樱梨
shizuku shinomiya shizuku 四宫宁月 四宮寧月 宁月
"""

# 尚未进入巡演目录的公开形态，只参与查询，不增加巡演主题或改变获得途径。
_OTHER_BANDS = {
    ("millsage", "茉团"): {
        "hotaru": "萤光猪", "natsume": "枣枣猪", "nagi": "凪糖猪", "mahoro": "快门猪", "houka": "花鼓猪",
    },
    ("一家DumbRock", "家团"): {
        "raika": "本垒猪", "miku": "果塔猪", "yomogi": "壮胆猪", "chieri": "大嗓猪", "shizuku": "冰棒猪",
    },
}
_TRANSLATE = str.maketrans("āīūēō", "aiueo", "·・･•∙‧⋅'’＊*!,")


def _key(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().translate(_TRANSLATE)
    return "".join(text.split())


def _build() -> tuple[dict[str, frozenset[str]], dict[str, str]]:
    forms: dict[str, set[str]] = defaultdict(set)
    names: dict[str, set[str]] = defaultdict(set)
    prefixes: dict[str, tuple[str, ...]] = {}
    form_names: dict[str, set[str]] = defaultdict(set)
    for key in MAIN_FORMS:
        role = CHARACTERS[key]
        forms[role.identity].add(role.name)
        if "形态" in role.character:
            form_names[role.name].add(role.character)
        else:
            names[role.identity].add(role.character)
        prefixes[role.identity] = (role.band, THEMES_BY_ID[role.band].band_name, *THEME_ALIASES[role.band])
    for spec in SP_BANDS.values():
        forms[CHARACTERS[spec.template_id].identity].add(spec.pig_name)
    forms["hina"].add(MIRRORS["clock"].name)
    for group, members in _OTHER_BANDS.items():
        for identity, name in members.items():
            forms[identity].add(name)
            prefixes[identity] = group

    index: dict[str, set[str]] = defaultdict(set)
    for line in _NAMES.strip().splitlines():
        identity, family, given, *tokens = line.split()
        for token in {identity, given, family + given, given + family, *names[identity], *tokens}:
            for prefix in ("", *prefixes[identity]):
                index[_key(prefix + token)].update(forms[identity])
    # 角色名可命中其所有形态。完整猪名与舞台形态则始终只代表一款。
    form_names["米歇尔猪"].update(("米歇尔", "michelle"))
    form_names["墨提斯猪"].update(("墨提斯", "mortis", "墨提斯/Mortis"))
    exact: dict[str, str] = {}
    for identity, pigs in forms.items():
        for name in pigs:
            for prefix in ("", *prefixes[identity]):
                exact[_key(prefix + name)] = name
                for alias in form_names[name]:
                    index[_key(prefix + alias)].add(name)
    for name, words in (
        ("绿茶猪", ("薇欧拉", "viola")),
        ("五条猪", ("五条悟", "gojo", "悟")),
        ("宿傩猪", ("两面宿傩", "sukuna")),
    ):
        exact[_key(name)] = name
        for word in words:
            index[_key(word)].add(name)
    return {key: frozenset(values) for key, values in index.items()}, exact


_INDEX, _EXACT = _build()
_MIRRORS = frozenset(spec.name for spec in MIRRORS.values())


def character_pigs(value: str) -> frozenset[str] | None:
    """None 表示沿用猪名搜索。已知称呼但指定形态不存在时返回空集合。"""
    key = _key(value)
    if key in _EXACT:
        return frozenset({_EXACT[key]})
    key = key.removesuffix("猪")
    for prefix in ("sp", "奇镜", "普通", ""):
        if not key.startswith(prefix):
            continue
        candidates = _INDEX.get(key[len(prefix):])
        if candidates is None:
            continue
        if prefix == "sp":
            return frozenset(n for n in candidates if n.startswith("SP·"))
        if prefix == "奇镜":
            return candidates & _MIRRORS
        if prefix == "普通":
            return frozenset(n for n in candidates if n not in _MIRRORS and not n.startswith("SP·"))
        return candidates
    return None
