"""生日群贺卡文案。按身份替换单人段子，同日寿星共用一张贺图。"""

from datetime import date

from .birthdays import Birthday
from .tour_catalog import THEMES_BY_ID

# 定制文案保留日期、角色和称呼占位符，礼物说明始终由发奖规则生成。
SPECIAL = {
    "aya": (
        "今天是 {month} 月 {day} 日，Pastel＊Palettes 的主唱丸山彩过生日！\n"
        "转发到五个群，彩彩就会来你家修车，边修边唱「修哇修哇」。她还会检查你的手机，"
        "看看你有没有黑彩彩。要是有，就把你给「劈瓦劈瓦」！\n"
        "我试过了，是假的，还被群友骂「邦批真恶心」。但今天真是彩彩的生日。彩彩，生日快乐！"
    ),
}

# 段子里的来访、礼物和动作均为玩笑。
_VISITS = """
kasumi 爬上你家屋顶找星星，顺手把你家门铃改成星形吉他独奏
tae 带着兔子来你家排练，等你数完兔子，客厅已经开场了
rimi 给你送一袋巧克力螺，等你开门，只剩一袋面包屑
saya 骑车给你送刚出炉的面包，敲门还能敲出一段鼓花
arisa 拎着盆栽来你家，一边说才没空一边帮你把键盘修好
ran 赶在日落前来你家插花，嘴上说跟平时一样，却把整条街都染红
moca 拿着你家钥匙去买面包，回来时面包没了，积分卡倒是满了
himari 来你家带头喊一声「诶诶哦」，你要记得接，她已经冷场三次了
tomoe 带太鼓来给你家门铃配伴奏，隔壁还以为商店街又办祭典
tsugumi 来给你冲杯咖啡，等你喝完，她连明天的排练表都排好了
hina 跑来教你弹吉他，问她怎么弹，她说跟着感觉噜起来就好
chisato 来帮你拍生日视频，你刚笑场她就温柔地说「再来一遍」
maya 带着一车器材来修你的耳机，等你睡醒还在讲麦克风的摆位
eve 来你家练习武士道，一刀把蛋糕分成五块，连草莓都一样大
yukina 亲自来督促你练声，结果你家猫一叫，老师就跟着猫走了
sayo 拿着节拍器来陪你练琴，休息时还会陪你分一包薯条
lisa 带着手烤曲奇上门，发现你熬夜后还会坐下来盯着你睡觉
ako 召唤暗黑之力替你吹蜡烛，结果帅气的咒语才念到一半就忘词了
rinko 半夜上线带你过本，打完才小声问你蛋糕想要哪种花边
kokoro 开着飞艇来你家接你，出门前记得笑，不然全团会再来一趟
kaoru 站在你家阳台下念情诗，念到蛋糕化了也没讲完什么叫虚幻
hagumi 跑来跟你接球，手套里还藏着一块热乎乎的可乐饼
kanon 带着水母气球来找你，记得去路口接她，她已经绕了三圈
misaki 来帮你搬蛋糕，你一眨眼门口就只剩下一只粉色大熊
mashiro 把你写进一首歌里，你刚问唱哪一句，她就躲到蝴蝶后面去了
toko 来给你拍张生日照，等你摆好姿势她已经发了九张花絮
nanami 说要给你画张普通的贺卡，画完大家都以为你家开了画展
tsukushi 拿着清单来主持派对，蜡烛数了五遍，忘了把自己算进去
rui 来教你用小提琴给门铃调音，顺便算出切蛋糕最省刀的办法
layer 背着贝斯来你家唱歌，低音一响连楼下的猫都跟着点头
lock 来你家办一场吉他现场，谢幕时还会认真请你再听一遍
masking 骑车给你送亲手做的小蛋糕，盒子一打开全是可爱小动物
pareo 来给你做应援造型，等你照镜子，连头发都换成了今天的团色
chu2 来给你家音响重新混音，报酬是冰箱里所有的牛肉干
tomori 抱着一盒石头来找你，每一颗都告诉你为什么值得被捡回来
anon 来帮你想个乐队名，第二天你会发现五个候选里都有她的名字
rana 顺着抹茶的味道找到你家，弹完一段吉他就把最后一口芭菲吃了
soyo 来给你泡壶红茶，顺便把你退过的群一个一个拉回来
taki 来你家改曲子，听说灯也要来，连夜把客厅收拾得干干净净
sakiko 来你家弹钢琴，你刚鼓掌就被问有没有组乐队的觉悟
uika 带你出门数星星，数到天亮才想起来蛋糕还在冰箱里
umiri 来给你的乐队当支援，打开日历才发现你家排在下个月
mutsumi 拎着黄瓜来敲门，放下就走，第二天门口又多了一袋
nyamu 来你家拍开箱，等你找到剪刀，她连结束语都录好了
arale 把你家客厅画成四格漫画，最后一格是你在给猪猪切蛋糕
nonoka 来你家办睡衣派对，开场第一曲还没唱完你就抱着蛋糕睡着了
ritsu 给你的闹钟配上贝斯，第二天整栋楼都准时起床
miyako 带彩铅来画蛋糕，画得太香，猪猪把贺卡咬掉了一个角
yuno 把生日派对搬到太空，你家的蛋糕会绕着猪猪转三圈
hotaru 来你家点亮舞台灯，蜡烛一吹，满屋子都是萤火
natsume 骑着春风给你送蛋糕，风太大，奶油先到家了
nagi 把你家窗外的雪捏成糖霜，等你伸手去接就全化在手心里
mahoro 来给你拍张合照，洗出来才发现每一张猪猪都在偷偷吃蛋糕
houka 用鼓点替你倒数，数到一的时候窗外刚好开出一朵烟花
raika 把生日愿望打成一记本垒打，记得去隔壁小区捡回来
miku 端着水果塔上门，打开盒子才发现猪猪已经替你尝过每一块了
yomogi 来陪你壮胆，结果你俩在门口互相加油，一直站到蜡烛烧完
chieri 来你家楼下喊生日快乐，隔壁三条街都跟着唱了起来
shizuku 带着一箱冰棒来按门铃，你再晚点开门就只能喝糖水了
"""
VISITS = dict(row.split(maxsplit=1) for row in _VISITS.strip().splitlines())


def greeting(day: date, members: tuple[Birthday, ...]) -> str:
    stamp = f"今天是 {day.month} 月 {day.day} 日，"
    if {m.identity for m in members} == {"hina", "sayo"}:
        return (stamp + "Pastel＊Palettes 的冰川日菜和 Roselia 的冰川纱夜一起过生日！\n"
                "转发到五个群，日菜就会拉着姐姐来你家弹双吉他。纱夜说先开节拍器，日菜说跟着感觉噜起来就好。"
                "等我拿着薯条去开门，门外只有两把吉他形状的气球。\n"
                "我试过了，是假的，还被群友骂「邦批真恶心」。但今天真是冰川姐妹的生日。日菜、纱夜，生日快乐！")
    member, = members
    key = member.identity
    if key in SPECIAL:
        return SPECIAL[key].format(month=day.month, day=day.day, character=member.character)
    nick, visit = member.nickname, VISITS[key]
    band = THEMES_BY_ID[member.band].band_name if member.band in THEMES_BY_ID else (
        "茉团" if member.band == "millsage" else "家团"
    )
    return (f"{stamp}{band} 的{member.character}过生日！\n"
            f"转发到五个群，{nick}就会{visit}。\n"
            f"我试过了，是假的，还被群友骂「邦批真恶心」。但今天真是{nick}的生日。{nick}，生日快乐！")
