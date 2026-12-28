"""限定乐队舞台形态。原团角色的参演身份、图源与收藏位保持一致。"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SPBand:
    band: str
    theme: str
    template_id: str
    title: str
    color: str

    @property
    def pig_name(self) -> str:
        return f"SP·{self.theme}猪"

    @property
    def badge(self) -> str:
        return f"{self.theme}之证"

    @property
    def frame(self) -> str:
        return f"{self.theme}舞台"

    @property
    def achievement(self) -> str:
        return f"安可·{self.theme}"


SP_BANDS = {
    spec.band: spec
    for spec in (
        SPBand("poppin", "星之奇迹", "pig-bandori-kasumi-star", "追星的吉他手", "#d84782"),
        SPBand("afterglow", "绯红落日", "pig-bandori-ran-red-highlight", "夕照中的独奏", "#bd3e54"),
        SPBand("pastel", "闪耀偶像", "pig-bandori-aya-idol", "聚光灯下的约定", "#dc649c"),
        SPBand("roselia", "苍蓝蔷薇", "pig-bandori-roselia-yukina", "蔷薇的咏叹调", "#6047ae"),
        SPBand("hhw", "世界微笑", "pig-bandori-hhw-happy", "快乐巡游领队", "#bd7309"),
        SPBand("morfonica", "蝶梦幻想", "pig-bandori-mashiro-daydream", "追蝶的织梦人", "#397fc3"),
        SPBand("ras", "极限音爆", "pig-bandori-ras-layer", "低音区的风暴", "#087e82"),
        SPBand("mygo", "迷星企鹅", "pig-bandori-tomori-penguin", "替星星写诗的人", "#2976a2"),
        SPBand("mujica", "终幕人偶", "pig-bandori-avemujica-sakiko", "月下的执偶人", "#933659"),
        SPBand("yumemita", "无限梦境", "pig-bandori-yumemita-arale", "像素造梦师", "#734bbf"),
    )
}
SP_BY_NAME = {spec.pig_name: spec for spec in SP_BANDS.values()}
