"""离线编译乐队生日蛋糕。运行 python -m tools.build_birthday_cakes [aya ...]。"""

from __future__ import annotations

import argparse
import asyncio
import math
from html import escape
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

from pig_catcher.domain.birthdays import BIRTHDAYS
from pig_catcher.rendering.birthday_palette import STYLES, CakeStyle

ART = Path(__file__).resolve().parents[1] / "pig_catcher" / "rendering" / "birthday_art"
# 每个插牌在 100×100 的格子内绘制，a / b / w / k 对应两层糖霜、白巧克力和可可描边。
CHARMS = {
    "star": '<path d="M50 5 64 33 96 38 73 60 78 92 50 77 22 92 27 60 4 38 36 33Z"/>'
            '<path class="w" d="M50 24 59 45 78 45 58 52 49 67 43 54 28 44 44 44Z"/>',
    "heart": '<path d="M50 91 8 50C-9 22 24 -11 50 22 76 -11 109 22 92 50Z"/>'
             '<path d="M17 35Q17 21 31 21" class="shine"/>',
    "bow": '<path d="M39 54 19 84 35 82 42 93 52 58 64 93 72 80 85 82 62 53Z" class="b"/>'
           '<path d="M50 34C18 9 4 1 5 38S12 79 50 55C86 80 95 76 95 38S84 7 50 34Z"/>'
           '<path d="M31 37 47 43 29 52M68 36 53 43 72 52" class="shine"/>'
           '<path d="M50 22 57 35 73 37 62 49 64 63 50 56 36 63 38 49 27 37 43 35Z" class="b"/>',
    "rabbit": '<path class="w" d="M19 61C-4 -7 17 -8 36 20L49 43H54L63 16C83 -6 101 8 81 61L88 88H12Z"/>'
              '<path d="M18 17 36 54M81 17 66 54" stroke="#ffc3c9" stroke-width="9"/>'
              '<path class="b" d="M26 70H74V85H26Z"/>',
    "cornet": '<path class="b" d="M5 43Q28 20 62 25C103 20 107 75 66 76L16 65Q5 63 5 43Z"/>'
              '<path d="M23 39Q15 54 29 65M40 31Q28 52 45 68M56 29Q40 53 60 73" class="shine"/>'
              '<ellipse cx="74" cy="51" rx="13" ry="18" fill="#83473e"/>',
    "loaf": '<path class="b" d="M10 80V52Q-5 28 15 20C22 8 37 12 43 17Q61 5 76 19Q103 27 88 56V84H10Z"/>'
            '<path d="M15 40Q15 19 35 22M44 20Q52 29 48 42M69 24Q78 33 73 46" class="shine"/>',
    "sprout": '<path fill="#899f56" d="M51 65C5 65 8 21 8 21Q43 18 51 49Q55 10 92 12C96 39 84 56 54 60Z"/>'
              '<path d="M48 62V78M23 37 49 54M75 30 54 54" class="shine"/><path d="M22 68H78L69 94H31Z"/>',
    "sunset": '<path d="M12 60A38 38 0 0 1 88 60Z" class="b"/><path d="M4 63H96L78 73H22ZM18 80H82L62 90H38Z"/>'
              '<path class="shine" d="M25 49Q33 32 54 34"/>',
    "drum": '<path d="M12 40H88V77Q48 97 12 77Z"/><path class="shine" d="M15 45 30 78 49 51 70 79 84 43"/>'
            '<ellipse class="w" cx="50" cy="38" rx="39" ry="14"/><path d="M18 9 56 38M83 6 46 31"/>',
    "cup": '<path d="M73 39Q106 30 91 56L72 64ZM6 31H78Q77 84 43 84T6 31Z"/>'
           '<ellipse cx="42" cy="31" rx="35" ry="12" fill="#ae6e49"/><path class="shine" d="M20 44 26 61"/>'
           '<path class="b" d="M28 54Q35 42 43 52Q52 42 58 54L43 70Z"/>',
    "orbit": '<circle cx="48" cy="48" r="33"/><ellipse rx="47" ry="11" cx="50" cy="50" '
             'transform="rotate(-32 50 50)" fill="none" stroke-width="9"/><circle cx="78" cy="13" r="9" class="b"/>'
             '<path class="shine" d="M28 40 35 29"/>',
    "crown": '<path class="b" d="M14 81 5 25 30 45 50 8 70 45 95 25 86 81Z"/>'
             '<path class="shine" d="M20 69H80"/><path d="M50 33 61 48 50 62 39 48Z"/>',
    "gear": '<path d="M36 6H64V19L77 25 87 19 98 42 85 50 85 61 95 70 76 88 66 78 58 82 53 96H32L30 78 19 72'
            ' 6 76 2 48 14 42 20 32 14 21 28 14 36 23Z"/><circle class="w" cx="49" cy="50" r="19"/>',
    "blossom": ''.join(f'<ellipse transform="rotate({i*72} 50 50)" cx="50" cy="28" rx="18" ry="23"/>'
                       for i in range(5)) + '<circle cx="50" cy="50" r="12" class="b"/>',
    "rose": '<path d="M48 12Q70 1 79 20Q101 27 89 51Q99 78 73 80Q52 104 32 84Q3 84 12 55Q-2 29 22 22Q28 5 48 12Z"/>'
            '<path class="shine" d="M22 40Q30 71 58 68 87 63 72 39 57 20 40 37 28 53 52 55 66 54 56 44"/>',
    "fries": '<path class="b" d="M24 66 9 16 22 12 38 58 35 7H48V59L61 7 74 11 65 58 81 20 94 25 76 66Z"/>'
             '<path d="M12 44Q50 62 88 44L78 92H22Z"/><path class="shine" d="M40 68H60"/>',
    "cookie": '<circle cx="50" cy="50" r="43" fill="#f8bd68"/>'
              + ''.join(f'<circle fill="#945643" cx="{x}" cy="{y}" r="5"/>'
                        for x, y in ((40, 22), (23, 49), (52, 46), (71, 33), (65, 67), (37, 72))),
    "bat": '<path class="b" d="M50 36 29 10 5 25Q22 34 6 59Q30 40 37 73L50 86 63 73Q70 40 94 59Q78 34 95 25'
           'L71 10Z"/><path d="M50 24 68 51 50 79 32 51Z"/>',
    "keys": '<rect x="5" y="22" width="90" height="59" rx="7" class="w"/>'
            '<path d="M28 25V79M50 25V79M72 25V79"/><path class="k" d="M22 23H34V53H22ZM65 23H77V53H65Z"/>',
    "croquette": '<ellipse cx="50" cy="50" rx="46" ry="33" fill="#f5ad55" transform="rotate(-22 50 50)"/>'
                 '<path d="M20 49 30 38M44 36 56 30M38 68 52 58M70 56 80 43" class="shine"/>',
    "jelly": '<path d="M21 45Q40 65 18 79T33 91M48 44Q66 70 46 85M76 45Q92 59 71 77L77 90" fill="none"/>'
             '<path d="M6 54Q9 6 50 6T94 54Q82 67 66 52Q50 70 34 52Q16 66 6 54Z"/>'
             '<path class="shine" d="M25 34 35 23"/>',
    "record": '<circle cx="50" cy="50" r="44" fill="#454069"/><circle cx="50" cy="50" r="21"/>'
              '<circle cx="50" cy="50" r="5" class="w"/><path class="shine" d="M18 41 29 24M70 77 83 58"/>',
    "butterfly": '<path d="M50 46C-12 -32 -1 54 25 58 5 89 32 96 50 62 68 96 95 89 75 58 101 54 112 -32 50 46Z"/>'
                 '<path class="shine" d="M23 31 38 46M77 31 62 46"/><path d="M50 40V68"/>',
    "camera": '<path d="M8 78V27H30L38 13H62L70 27H92V78Z"/><circle cx="51" cy="52" r="21" class="w"/>'
              '<circle cx="51" cy="52" r="12" class="b"/><circle cx="79" cy="38" r="3" class="w"/>',
    "cat": '<path d="M10 52 14 9 38 29Q49 22 63 29L88 9 91 52Q90 87 50 87T10 52Z"/>'
           '<path d="M20 51H33M67 51H80M40 63Q45 71 50 63Q56 71 61 63" fill="none"/>',
    "acorn": '<path fill="#d79953" d="M20 34H80C87 70 62 85 52 95Q11 73 20 34Z"/>'
             '<path class="b" d="M8 44Q9 12 44 13L50 4H57L59 14Q93 14 92 44Z"/>',
    "feather": '<path class="w" d="M14 82Q6 44 31 21Q57 4 95 8L79 39 62 46 75 50 55 69 30 77Z"/>'
               '<path fill="none" d="M5 93 70 28"/>',
    "bolt": '<path class="b" d="M46 7H81L58 39H86L26 96 43 59H15Z"/>',
    "glasses": '<circle cx="25" cy="54" r="22" class="w"/><circle cx="75" cy="54" r="22" class="w"/>'
               '<path d="M2 28 5 47M95 47 98 28M47 44H53M14 54 24 43M65 54 75 43" fill="none"/>',
    "headset": '<path fill="none" stroke-width="12" d="M15 68V46A35 35 0 0 1 85 46V68"/>'
               '<path d="M13 36 9 7 34 16M87 36 91 7 66 16"/><rect x="3" y="43" width="25" height="42" rx="10"/>'
               '<rect x="72" y="43" width="25" height="42" rx="10"/>',
    "penguin": '<path fill="#38548c" d="M13 57Q13 6 50 6T87 57Q90 92 50 92T13 57Z"/>'
               '<path class="w" d="M50 35Q20 19 29 56Q17 82 50 82T71 56Q80 19 50 35Z"/>'
               '<path d="M41 47H59L50 55Z" class="b"/><path d="M37 42H38M62 42H63"/>',
    "panda": '<circle cx="21" cy="21" r="16" class="k"/><circle cx="79" cy="21" r="16" class="k"/>'
             '<ellipse cx="50" cy="54" rx="41" ry="35" class="w"/>'
             '<ellipse cx="31" cy="51" rx="10" ry="13" class="k"/><ellipse cx="69" cy="51" rx="10" ry="13" class="k"/>'
             '<path d="M46 68H54"/>',
    "moon": '<path class="b" d="M64 7Q27 50 91 72A44 44 0 1 1 64 7Z"/>'
            '<path d="M79 10 85 24 99 29 85 36 79 49 72 36 59 29 72 24Z"/>',
    "anchor": '<circle cx="50" cy="20" r="13" class="w"/><path d="M50 34V86M26 43H74M10 63Q50 114 90 63" '
              'stroke-width="9" fill="none"/><path d="M7 73 7 53 23 63M77 63 93 53 93 73Z"/>',
    "cucumber": '<circle fill="#5eaa6f" cx="50" cy="50" r="44"/><circle fill="#deed9a" cx="50" cy="50" r="34"/>'
                + ''.join(f'<path transform="rotate({i*120} 50 50)" d="M50 23 57 42H43Z" class="w"/>'
                          for i in range(3)),
    "megaphone": '<path class="b" d="M25 55H44L50 91H29Z"/><path d="M6 38H33L87 10V79L33 57H6Z"/>'
                 '<path class="shine" d="M42 42 73 28"/>',
    "robot": '<path d="M50 14V29"/><circle class="b" cx="50" cy="11" r="6"/>'
             '<rect class="w" x="7" y="26" rx="18" width="86" height="59"/>'
             '<rect x="19" y="37" width="62" height="32" rx="12"/><path d="M37 49V57M63 49V57"/>',
    "lollipop": '<path d="M27 94 55 39" stroke-width="11"/><circle class="w" cx="57" cy="37" r="34"/>'
                '<path fill="none" d="M58 39Q45 30 62 24Q82 25 73 47Q59 66 40 49Q21 25 52 7"/>',
    "berry": '<path d="M50 93Q-9 52 20 28Q50 6 80 28Q109 52 50 93Z"/>'
             '<path class="b" d="M50 29 29 40 31 28 14 17 39 18 51 5 58 18 86 15 69 28 71 40Z"/>'
             '<path class="shine" d="M33 47V49M48 61V63M66 47V49"/>',
    "baseball": '<circle class="w" cx="50" cy="50" r="43"/>'
                '<path fill="none" stroke="#ed6c74" stroke-dasharray="5 5" d="M24 17Q55 50 25 84M76 17Q45 50 75 84"/>',
    "book": '<path class="w" d="M5 17Q31 11 50 23Q69 11 95 17V81Q75 73 50 87Q25 73 5 81Z"/>'
            '<path d="M50 25V85M16 32 35 35M16 47 35 50M65 35 84 32M65 50 84 47"/>',
    "ice": '<path class="b" d="M41 58H59V91Q50 100 41 91Z"/><rect x="22" y="4" width="56" height="68" rx="19"/>'
           '<path class="shine" d="M35 28V52M52 18V52"/>',
}


def _definitions(style: CakeStyle) -> str:
    return f"""
    <style>
      .w{{fill:#fff9ed}}.a{{fill:{style.icing}}}.b{{fill:{style.trim}}}.k{{fill:#4d3451}}
      .shine{{fill:none;stroke:#fff6e5;stroke-width:5;stroke-linecap:round}}
    </style>
    <defs>
      <linearGradient id="fondant">
        <stop stop-color="{style.icing}"/><stop offset=".17" stop-color="#fff" stop-opacity=".63"/>
        <stop offset=".54" stop-color="#fff" stop-opacity=".23"/><stop offset=".92" stop-color="#8e4467"
        stop-opacity=".18"/><stop offset="1" stop-color="{style.icing}"/>
      </linearGradient>
      <linearGradient id="cream" x2=".2" y2="1">
        <stop stop-color="#ffffff"/><stop offset=".58" stop-color="#fffae9"/>
        <stop offset="1" stop-color="#f4c8ba"/>
      </linearGradient>
      <linearGradient id="mix" x2="0" y2="1">
        <stop stop-color="{style.icing}"/><stop offset="1" stop-color="#fff4e1"/>
      </linearGradient>
      <linearGradient id="jam" x2=".8" y2="1">
        <stop stop-color="#ffb98e"/><stop offset=".44" stop-color="#ff6469"/><stop offset="1" stop-color="#be4050"/>
      </linearGradient>
      <g id="whip" stroke-linejoin="round">
        <ellipse cy="3" rx="42" ry="13" fill="#924860" opacity=".22"/>
        <path fill="url(#cream)" stroke="#dea78b" stroke-width="3"
          d="M-37 -10C-43 -21 -30 -29 -25 -35C-11 -46 4 -45 0 -64C27 -59 24 -40 32 -34C54 -17 39 3 14 6
          Q-23 12 -37 -10Z"/>
        <path d="M7 -57C12 -27 -27 -38 -24 -6M19 -43C23 -22 -2 -18 -4 2M30 -30Q38 -14 17 0"
          fill="none" stroke="#efc4a6" stroke-width="5" stroke-linecap="round"/>
        <path d="M-29 -18Q-27 -29 -13 -33M14 -23Q7 -20 4 -14" fill="none" stroke="#fff" stroke-width="6"
          stroke-linecap="round"/>
      </g>
      <g id="berry" transform="rotate(-12)">
        <path d="M-30 -41Q-26 -74 0 -69Q36 -67 34 -42C28 -22 8 3 0 3Q-22 -8 -30 -41Z"
             fill="url(#jam)" stroke="#cd5251" stroke-width="3"/>
        <path fill="#68ae66" stroke="#558450" stroke-width="3" stroke-linejoin="round"
          d="M-4 -67Q-14 -82 -29 -69L-13 -63 -36 -56Q-20 -49 -10 -56L-5 -43 6 -57Q21 -47 29 -55L16 -63
          26 -72Q11 -78 4 -68L4 -83 -2 -82Z"/>
        <path d="M-19 -40V-37M-6 -29V-26M10 -37V-34M17 -49V-46M7 -18V-15" stroke-width="4" stroke="#ffe99c"
             stroke-linecap="round"/><ellipse cx="-16" cy="-45" rx="6" ry="8" fill="#fff" opacity=".58"/>
      </g>
      <g id="candle">
        <rect x="-12" y="-114" width="24" height="114" rx="8" class="w" stroke="#ac775e" stroke-width="3"/>
        <path d="M-10 -92 10 -103M-10 -67 10 -78M-10 -42 10 -53M-10 -17 10 -28"
          fill="none" stroke="{style.icing}" stroke-width="11"/>
        <path d="M0 -114V-130" stroke="#97645b" stroke-width="4"/>
        <path d="M0 -122C-37 -132 -8 -154 3 -174C5 -151 34 -127 0 -122Z" fill="#ffad3d" stroke="#e88c42"
         stroke-width="3"/><path d="M0 -125Q-16 -131 0 -153Q13 -128 0 -125" fill="#fff1ab"/>
      </g>
      <g id="spark">
        <path d="M0 -23 6 -6 22 0 6 6 0 23 -6 6 -22 0 -6 -6Z" fill="#ffdf76" stroke="#e49f4f" stroke-width="3"/>
      </g>
      <g id="pheart" stroke-linejoin="round">
        <path class="a" d="M-20 -8H-15V-13H-5V-8H5V-13H15V-8H20V3H15V8H10V13H5V18H-5V13H-10V8H-15V3H-20Z"/>
        <path fill="#fff" d="M-14 -6H-7V-2H-10V2H-14Z"/>
      </g>
    </defs>"""


def _decoration(name: str, x: float, y: float, scale: float = 1, angle: float = 0) -> str:
    return f'<use href="#{name}" transform="translate({x:.1f} {y:.1f}) rotate({angle}) scale({scale:.2f})"/>'


def _cakeside(radius: int, height: int, count: int, top: int, *, upper: bool = False) -> str:
    r, ry = radius, round(radius * .28)

    def edge(x: float) -> float:
        return ry * math.sqrt(max(0, 1 - (x / r) ** 2))

    body = f"M{-r} 0H{r}V{height}A{r} {ry} 0 0 1 {-r} {height}Z"
    # 在奶霜的弧形边缘沿投影椭圆等角排花，避免中心奶油花互相遮挡。
    frosting = f"M{-r} -1H{r}V15"
    for i in range(count):
        x0 = r * math.cos(i * math.pi / count)
        x1 = r * math.cos((i + 1) * math.pi / count)
        y1 = edge(x1) + 15
        y = edge((x0 + x1) / 2) + (62 if i % 2 else 44)
        frosting += f" Q{(x0+x1)/2:.1f} {y:.1f} {x1:.1f} {y1:.1f}"
    icing = f"""
      <path d="{body}" class="a"/><path d="{body}" fill="url(#fondant)" stroke="#9d6262" stroke-width="4"/>
      <path d="M{-r} {height-30}A{r} {ry} 0 0 0 {r} {height-30}" stroke="#fff6e0" stroke-width="21" fill="none"/>
      <path d="M{-r} {height-30}A{r} {ry} 0 0 0 {r} {height-30}" stroke="#cd7872" stroke-opacity=".6"
        stroke-dasharray="14 13" stroke-width="4" fill="none"/>
      <path d="{frosting}Z" fill="url(#cream)" stroke="#bd7c74" stroke-width="3"/>
      <ellipse rx="{r}" ry="{ry}" fill="#fff8e9" stroke="#bc806a" stroke-width="4"/>
      <ellipse rx="{r-21}" ry="{ry-6}" fill="url(#mix)" stroke="#ffe4c1" stroke-width="4"/>
      <ellipse rx="{r-43}" ry="{ry-16}" fill="none" stroke="#fff" stroke-width="6" stroke-dasharray="4 12"/>
    """
    pearls = []
    for i in range(25):
        x = (r - 5) * math.cos(i * math.pi / 24)
        y = height + edge(x)
        pearls.append(f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="19" ry="13" stroke="#dbab94" stroke-width="2" '
                      'fill="url(#cream)"/>')
    for x in (-.78, -.64, .64, .78):
        y = edge(x * r) + height * .5
        pearls.append(f'<circle cx="{x*r:.1f}" cy="{y:.1f}" r="9" fill="#fff2c3" stroke="#e3a953" stroke-width="3"/>')
    if upper:
        pearls.extend(_decoration("spark", x, edge(x) + height * .51, .58) for x in (-95, -47, 0, 47, 95))
    return f'<g transform="translate(400 {top})">{icing}{"".join(pearls)}</g>'


def _signature(name: str, y: int) -> str:
    size = min(53, 368 // max(len(name), 1))
    return f"""
      <g transform="translate(400 {y})">
        <path d="M-110 -14 -215 -45 -204 -7 -226 20 -110 32ZM110 -14 215 -45 204 -7 226 20 110 32Z"
          class="b" stroke="#a96055" stroke-width="4" stroke-linejoin="round"/>
        <rect x="-154" y="-45" width="308" height="94" rx="45" fill="#8a4d44" opacity=".32"/>
        <rect x="-154" y="-51" width="308" height="94" rx="45" fill="#fff9e6" stroke="#a76556" stroke-width="4"/>
        <rect x="-144" y="-41" width="288" height="75" rx="35" fill="none" stroke="#e1a265" stroke-width="3"
          stroke-dasharray="8 6"/>
        <text y="13" fill="#744141" font-size="{size}" text-anchor="middle" font-weight="bold"
          font-family="Segoe Print, Comic Sans MS, sans-serif">{escape(name)}</text>
      </g>"""


def cake_svg(key: str) -> str:
    style = STYLES[key]
    name = {"chu2": "CHU²", "layer": "LAYER", "lock": "LOCK", "masking": "MASKING",
            "pareo": "PAREO"}.get(key, key.capitalize())
    tier = style.shape == "tier"
    radius, top, count = {
        "tier": (296, 432, 13), "tall": (246, 279, 11),
        "wide": (310, 355, 15), "scallop": (278, 317, 9),
    }[style.shape]
    crown, half = (280, 211) if tier else (top, radius)
    bottom = 598
    parts = [
        '<ellipse cx="400" cy="680" rx="328" ry="88" opacity=".16" fill="#864862"/>',
        '<ellipse cx="400" cy="649" rx="358" ry="110" fill="#daa495" stroke="#ad7065" stroke-width="4"/>',
        '<ellipse cx="400" cy="633" rx="362" ry="112" fill="#fff8dd" stroke="#b57866" stroke-width="5"/>',
        '<ellipse cx="400" cy="634" rx="347" ry="103" fill="none" stroke="#e9b969" stroke-width="7"/>',
        '<ellipse cx="400" cy="633" rx="326" ry="88" opacity=".48" class="a"/>',
        _cakeside(radius, bottom - top, count, top),
    ]
    if tier:
        parts.extend((_decoration("berry", 146, 450, .85, -12), _decoration("berry", 654, 450, .85, 16),
                      _cakeside(half, 143, 9, crown, upper=True)))
    # 插牌的白巧克力轮廓独立于奶油层，甜点上的配饰只取本地预设。
    for sign in (-1, 1):
        x = 400 + sign * half * .65
        parts.extend((_decoration("candle", x, crown - 15, 1.04, 7 * sign),
                      _decoration("whip", x, crown - 6, .94),
                      _decoration("berry", 400 + sign * half * .84, crown + 14, 1.14, 14 * sign)))
    tag_y = crown - 135
    parts.append(f"""
      <g transform="translate(400 {tag_y})">
        <rect x="-8" y="45" width="16" height="104" rx="6" stroke="#b27b59" stroke-width="3" fill="#eeb575"/>
        <circle r="104" cy="5" fill="#a86456" opacity=".48"/>
        <circle r="103" fill="#ffedca" stroke="#b86c54" stroke-width="5"/>
        <circle r="94" fill="#fff9f4" stroke="{style.trim}" stroke-width="5" stroke-dasharray="9 6"/>
        <g transform="scale(1.64) translate(-50 -50)" stroke="#874c5f" stroke-width="3.5"
           stroke-linejoin="round" stroke-linecap="round" class="a">{CHARMS[style.charm]}</g>
      </g>""")
    n = 8 if half < 240 else 10
    for i in range(n + 1):
        a = math.pi * i / n
        x, y = 400 + (half - 26) * math.cos(a), crown + (half * .28 - 3) * math.sin(a)
        parts.append(_decoration("whip" if i % 2 == 0 else "berry", x, y, .9 if half < 240 else .98))
    for x in (-1, 1):
        parts.extend((_decoration("spark", 400 + x * (half + 28), crown - 102, 1),
                      _decoration("spark", 400 + x * 135, tag_y - 62, .66),
                      _decoration("pheart", 400 + x * (half - 14), tag_y - 17, 1.2, 9 * x)))
    parts.append(_signature(name, int(.28 * radius + (top + bottom) / 2 + 4)))
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="800" viewBox="0 0 800 800">'
            + _definitions(style) + "".join(parts) + "</svg>")


async def build(keys: list[str]) -> None:
    if STYLES.keys() != BIRTHDAYS.keys() or not set(keys) <= STYLES.keys():
        raise ValueError("蛋糕名单与生日表不符")
    if ART.resolve() != ART:
        raise ValueError("请使用包内生日素材目录")
    ART.mkdir(exist_ok=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=True)
        page = await browser.new_page(viewport={"width": 800, "height": 800}, offline=True)
        try:
            for key in keys:
                dest = ART / f"{key}.png"
                if dest.resolve() != dest:
                    raise ValueError("生日蛋糕目标路径不是普通文件")
                await page.set_content(
                    '<!doctype html><meta charset="utf-8"><style>body{margin:0}svg{display:block}</style>'
                    + cake_svg(key)
                )
                await page.evaluate("document.fonts.ready")
                raw = await page.screenshot(type="png", omit_background=True)
                with Image.open(BytesIO(raw)) as image:
                    if (image.size != (800, 800) or image.mode != "RGBA"
                            or image.getchannel("A").getextrema() != (0, 255)):
                        raise ValueError(f"{key} 蛋糕缺少透明通道或画面尺寸有误")
                if not dest.exists() or dest.read_bytes() != raw:
                    dest.write_bytes(raw)
                print(f"{key} {BIRTHDAYS[key].food_name} {len(raw)} bytes")
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keys", nargs="*")
    asyncio.run(build(parser.parse_args().keys or list(BIRTHDAYS)))
