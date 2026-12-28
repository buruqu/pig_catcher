"""乐队生日配色。前两色为糖衣和配色，饰件与蛋糕轮廓供离线烘焙使用。"""

from typing import NamedTuple


class CakeStyle(NamedTuple):
    icing: str
    trim: str
    charm: str
    shape: str


# 饰件取自本地乐队猪猪的个人标签。双形态只做一份。
STYLES = {
    "kasumi": CakeStyle("#F34781", "#FFBF3F", "star", "tier"),
    "tae": CakeStyle("#438DD9", "#FEA8C9", "rabbit", "tall"),
    "rimi": CakeStyle("#EE83AA", "#9C5C48", "cornet", "wide"),
    "saya": CakeStyle("#F5AB47", "#E36550", "loaf", "scallop"),
    "arisa": CakeStyle("#AD75CC", "#50B792", "sprout", "tier"),
    "ran": CakeStyle("#DE4353", "#55496B", "sunset", "tall"),
    "moca": CakeStyle("#75CACC", "#DEA058", "loaf", "wide"),
    "himari": CakeStyle("#F0779E", "#F6BD4E", "heart", "scallop"),
    "tomoe": CakeStyle("#D65347", "#FFD064", "drum", "tier"),
    "tsugumi": CakeStyle("#E78849", "#8D5B4E", "cup", "tall"),
    "aya": CakeStyle("#FF79AD", "#F7C342", "bow", "tier"),
    "hina": CakeStyle("#51CFC1", "#7286ED", "orbit", "tall"),
    "chisato": CakeStyle("#EAC160", "#6CBCD9", "crown", "scallop"),
    "maya": CakeStyle("#70B987", "#F5B562", "gear", "wide"),
    "eve": CakeStyle("#B89ADE", "#EC84A2", "blossom", "tall"),
    "yukina": CakeStyle("#876ABB", "#628DED", "rose", "tier"),
    "sayo": CakeStyle("#52BFB9", "#F0B159", "fries", "scallop"),
    "lisa": CakeStyle("#E66878", "#99604D", "cookie", "wide"),
    "ako": CakeStyle("#AC5BBC", "#493C70", "bat", "tall"),
    "rinko": CakeStyle("#928FB8", "#454273", "keys", "tier"),
    "kokoro": CakeStyle("#F9C743", "#FF7891", "crown", "tier"),
    "kaoru": CakeStyle("#B06BC7", "#EE997B", "rose", "tall"),
    "hagumi": CakeStyle("#FD964A", "#76BB75", "croquette", "wide"),
    "kanon": CakeStyle("#69C8EA", "#C094E0", "jelly", "scallop"),
    "misaki": CakeStyle("#E36598", "#F9C046", "record", "tall"),
    "mashiro": CakeStyle("#81B6E5", "#A88CDB", "butterfly", "tier"),
    "toko": CakeStyle("#F28D88", "#59C4CE", "camera", "wide"),
    "nanami": CakeStyle("#89BF9C", "#FFA282", "cat", "scallop"),
    "tsukushi": CakeStyle("#E68A69", "#B5779B", "acorn", "tall"),
    "rui": CakeStyle("#5269B0", "#DA9857", "feather", "scallop"),
    "layer": CakeStyle("#BA5072", "#7473D3", "bolt", "tall"),
    "lock": CakeStyle("#63B69F", "#DF8BA7", "glasses", "wide"),
    "masking": CakeStyle("#E5AB4B", "#53618D", "gear", "tier"),
    "pareo": CakeStyle("#F27FBF", "#70DAE2", "bow", "scallop"),
    "chu2": CakeStyle("#8B70C3", "#48CFDD", "headset", "tall"),
    "tomori": CakeStyle("#5FB4DD", "#F2B754", "penguin", "scallop"),
    "anon": CakeStyle("#FC94A6", "#76C5E5", "star", "tall"),
    "rana": CakeStyle("#91BB77", "#BF935F", "cat", "wide"),
    "soyo": CakeStyle("#ECBE72", "#CA7355", "cup", "tier"),
    "taki": CakeStyle("#8C74B9", "#4D476B", "panda", "scallop"),
    "sakiko": CakeStyle("#6C98D9", "#6557A2", "keys", "tier"),
    "uika": CakeStyle("#E7B958", "#EF818C", "moon", "tall"),
    "umiri": CakeStyle("#518CB5", "#69C5C3", "anchor", "scallop"),
    "mutsumi": CakeStyle("#7DAE7E", "#F6BA73", "cucumber", "wide"),
    "nyamu": CakeStyle("#BD79C9", "#6298E0", "camera", "tier"),
    "arale": CakeStyle("#F65B9D", "#36CADA", "megaphone", "tall"),
    "nonoka": CakeStyle("#CD9EDA", "#6399D2", "rabbit", "scallop"),
    "ritsu": CakeStyle("#508ADF", "#65D4C1", "robot", "wide"),
    "miyako": CakeStyle("#F4AC71", "#E57CA5", "feather", "tier"),
    "yuno": CakeStyle("#CB6099", "#4E4871", "headset", "wide"),
    "hotaru": CakeStyle("#84C893", "#F7B05E", "sprout", "scallop"),
    "natsume": CakeStyle("#DE765D", "#8D82C5", "sunset", "tier"),
    "nagi": CakeStyle("#88B3D0", "#ED8FAA", "lollipop", "tall"),
    "mahoro": CakeStyle("#BD89B7", "#FFBD80", "camera", "wide"),
    "houka": CakeStyle("#F98B85", "#81BE61", "berry", "scallop"),
    "raika": CakeStyle("#E75F58", "#548BC4", "baseball", "wide"),
    "miku": CakeStyle("#F4B853", "#E27588", "berry", "tier"),
    "yomogi": CakeStyle("#9891B3", "#87C095", "book", "scallop"),
    "chieri": CakeStyle("#EF84A0", "#FFB84F", "megaphone", "wide"),
    "shizuku": CakeStyle("#66BFDA", "#9990DD", "ice", "tall"),
}
