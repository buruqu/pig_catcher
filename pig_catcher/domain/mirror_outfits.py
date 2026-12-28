"""Names shared by mirror rewards, outfit selection and card rendering."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MirrorSet:
    theme: str
    achievement: str
    title: str
    badge: str
    frame: str
    color: str
    pig: str


MIRROR_SETS = {
    "clock": MirrorSet("九点四十七分", "永远的九点四十七", "准点报时员", "黄铜时针", "星轨时钟框", "#B46A26", "报时猪"),
    "alice": MirrorSet("云端存档点", "冒险，从一小步开始", "小小勇者", "光之剑", "像素存档框", "#3267D9", "爱丽丝猪"),
}


def mirror_set_key(name: str) -> str | None:
    text = name.strip()
    for key, outfit in MIRROR_SETS.items():
        if text in {outfit.pig, outfit.pig.removesuffix("猪"), outfit.achievement, outfit.theme, f"mirror-{key}"}:
            return key
    return None
