"""SP 乐队舞台外观。素材只由登记的乐队和内置矢量图形绘制，不接受外部 URI。"""

from __future__ import annotations

from base64 import b64encode
from functools import lru_cache
from html import escape
from typing import Any

from ..domain.sp_bands import SP_BANDS, SPBand
from ..domain.tour_catalog import THEMES_BY_ID

# 夜幕与灯光。纹章使用各自独立的 100 × 100 画布。
_PALETTES = {
    "poppin": ("#5b154e", "#ffab69"),
    "afterglow": ("#42162e", "#ff9b43"),
    "pastel": ("#803c79", "#80efe0"),
    "roselia": ("#171b57", "#87b5ff"),
    "hhw": ("#763911", "#ffe047"),
    "morfonica": ("#324484", "#8bfffb"),
    "ras": ("#132a45", "#4effbe"),
    "mygo": ("#11345e", "#6ce6ff"),
    "mujica": ("#321831", "#ff9b92"),
    "yumemita": ("#341d70", "#ffa0fb"),
}
_CRESTS = {
    "poppin": (
        '<path d="M53 6 65 35 96 38 72 59 80 90 53 73 25 90 33 59 10 38 41 35Z"/>'
        '<path fill="#fff" d="M51 19 57 41 82 43 55 50 38 71 44 48 24 42 46 41Z"/>'
    ),
    "afterglow": (
        '<path d="M18 57a32 32 0 0 1 64 0ZM10 63H90L78 70H22ZM27 76H73L61 83H39Z"/>'
        '<path stroke="currentColor" stroke-width="5" d="M50 6V18M17 17 26 26M83 17 74 26M4 42H14M86 42H96"/>'
    ),
    "pastel": (
        "".join(f'<ellipse cx="50" cy="26" rx="15" ry="21" transform="rotate({a} 50 50)"/>' for a in range(0, 360, 72))
        + '<circle cx="50" cy="50" r="15" fill="#fff"/>'
        '<path d="M50 38 54 47 63 50 54 54 50 63 46 54 37 50 46 47Z"/>'
    ),
    "roselia": (
        '<path d="M51 6 71 17 90 21 93 49 80 74 56 85 31 82 9 63 7 33 29 18Z"/>'
        '<path fill="none" stroke="#fff" stroke-width="4" d="M26 23Q20 53 57 60Q80 58 76 30'
        'Q47 10 33 35Q28 46 52 50Q70 48 56 35L43 39M14 48Q41 56 47 76M48 76Q62 61 84 48"/>'
    ),
    "hhw": (
        "".join(f'<path d="M45 14 50 2 55 14Z" transform="rotate({a} 50 50)"/>' for a in range(0, 360, 30))
        + '<circle cx="50" cy="50" r="31"/><path d="M33 46Q38 35 43 46M57 46Q62 35 67 46'
        'M34 56Q50 76 66 56" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round"/>'
    ),
    "morfonica": (
        '<path d="M48 47Q-8 -17 9 37Q13 60 31 55Q8 69 28 84Q44 95 48 60L52 60'
        'Q56 95 72 84Q92 69 69 55Q87 60 91 37Q108 -17 52 47Z"/>'
        '<path fill="none" stroke="#fff" stroke-width="4" d="M17 30 41 50M83 30 59 50M35 74 44 60M65 74 56 60"/>'
        '<path fill="none" stroke="currentColor" stroke-width="4" d="M36 18Q50 30 50 55Q50 30 64 18"/>'
    ),
    "ras": (
        '<circle cx="50" cy="50" r="36" fill="none" stroke="currentColor" stroke-width="6" '
        'stroke-dasharray="71 42" transform="rotate(-60 50 50)"/>'
        '<path d="M55 5H76L55 40H82L30 96 44 58H20Z"/>'
    ),
    "mygo": (
        '<path d="M49 8Q77 5 79 45L93 70 79 65Q72 93 50 90Q28 93 21 65L7 70 21 45Q24 7 49 8Z"/>'
        '<path fill="#fff" d="M50 32C29 14 24 42 34 49Q19 82 50 84Q81 82 66 49C76 16 56 21 50 32Z"/>'
        '<circle cx="40" cy="37" r="3.5"/><circle cx="60" cy="37" r="3.5"/>'
        '<path fill="#ffad5c" d="M42 43H58L50 50Z"/><path d="M26 50Q51 56 74 50V59L63 61 70 76 60 79 54 61H26Z"/>'
    ),
    "mujica": (
        '<path d="M7 23 32 29 50 19 68 29 93 23Q88 70 55 70L50 82 45 70Q12 70 7 23Z"/>'
        '<path fill="#fff" d="M19 40Q39 36 45 53Q22 56 19 40M81 40Q61 36 55 53Q78 56 81 40M50 26 55 36 50 44 45 36Z"/>'
    ),
    "yumemita": (
        '<path d="M9 26H19V16H40V26H60V16H81V26H91V56H81V66H71V76H61V86H39V76H29V66H19V56H9Z"/>'
        '<path fill="#fff" d="M20 29H39V38H29V47H20ZM62 47H72V57H62V67H52V57H62Z"/>'
    ),
}


def add_stage_definitions(data: dict[str, Any]) -> None:
    """沿用原来的三个槽位，背景是边框的一部分。"""
    for band, spec in SP_BANDS.items():
        theme = f"sp-{band}"
        data["themes"][theme] = {"color": spec.color}
        for kind in ("title", "badge", "frame"):
            data["entries"].append(
                {
                    "id": f"{kind}-{theme}",
                    "kind": kind,
                    "theme": theme,
                    "name": getattr(spec, kind),
                    "emblem": band,
                    "stage_band": band,
                    "stage_achievement": spec.achievement,
                    "aliases": [spec.pig_name] if kind == "frame" else [],
                }
            )


def _svg(spec: SPBand, width: int, height: int, elements: str) -> str:
    ink, light = _PALETTES[spec.band]
    crest = _CRESTS[spec.band].replace("#fff", ink)
    art = f"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
        width="{width}" height="{height}" viewBox="0 0 {width} {height}">
      <defs>
        <linearGradient id="metal" x1="0" y1="0" x2=".5" y2="1">
          <stop stop-color="#fff7dd"/><stop offset=".25" stop-color="#dfac60"/>
          <stop offset=".48" stop-color="#fff9db"/><stop offset=".72" stop-color="#d39a51"/>
          <stop offset="1" stop-color="#fff2cd"/>
        </linearGradient>
        <linearGradient id="silk" x2=".93" y2=".6">
          <stop stop-color="{spec.color}"/><stop offset=".5" stop-color="{ink}"/>
          <stop offset=".86" stop-color="{spec.color}"/><stop offset="1" stop-color="{ink}"/>
        </linearGradient>
        <radialGradient id="glow"><stop stop-color="{light}"/>
          <stop offset="1" stop-color="{light}" stop-opacity="0"/></radialGradient>
        <g id="crest" fill="currentColor">{crest}</g>
        <path id="star" d="M0 -10Q1 -1 8 0Q1 1 0 10Q-1 1 -8 0Q-1 -1 0 -10Z"/>
      </defs>
      {elements}</svg>"""
    return "data:image/svg+xml;base64," + b64encode(art.encode("utf-8")).decode("ascii")


def _stars(width: int, height: int, count: int, color: str) -> str:
    # 固定星位，重复截图及动图每一帧保持一致。
    return "".join(
        f'<use xlink:href="#star" fill="{color}" transform="translate({(i * 223) % width} '
        f'{(i * i * 41 + i * 73) % height}) scale({0.3 + i % 6 * 0.18:.2f})"/>'
        for i in range(1, count + 1)
    )


def _plate(spec: SPBand, badge: bool) -> str:
    ink, light = _PALETTES[spec.band]
    label = THEMES_BY_ID[spec.band].band_name
    name = escape(spec.badge if badge else spec.title)
    paper, text, trim = ("#fff9ed", ink, spec.color) if badge else ("url(#silk)", "#fff", "#fff1c5")
    body = (
        "M142 52H1089L1176 180 1089 308H142L27 180Z"
        if badge
        else ("M153 43H1047L1110 92 1176 180 1110 268 1047 317H153L24 180Z")
    )
    return _svg(
        spec,
        1200,
        360,
        f"""
      <path d="{body}" fill="{paper}" stroke="{ink}" stroke-width="16"/>
      <path d="{body}" fill="none" stroke="url(#metal)" stroke-width="10"/>
      <path d="M158 74H1064L1140 180 1064 286H158" fill="none" stroke="{trim}" stroke-width="3"/>
      <path d="M288 80 500 80 300 278H174ZM1035 82H1067L886 279H847Z" fill="{light}" opacity=".13"/>
      <ellipse cx="292" cy="167" rx="220" ry="127" fill="url(#glow)" opacity=".45"/>
      <g transform="translate(302 84)">{_stars(780, 188, 15, trim)}</g>
      <path d="M102 69 200 12 298 69 345 180 298 291 200 348 102 291 55 180Z"
            fill="url(#silk)" stroke="url(#metal)" stroke-width="8"/>
      <circle cx="200" cy="180" r="117" fill="{ink}" stroke="url(#metal)" stroke-width="6"/>
      <circle cx="200" cy="180" r="103" fill="none" stroke="{light}" stroke-dasharray="4 8" stroke-width="4"/>
      <use xlink:href="#crest" transform="translate(105 85) scale(1.9)" color="#ffe6a0"/>
      <use xlink:href="#star" transform="translate(1082 180) scale(3.5)" fill="url(#metal)"/>
      <g text-anchor="middle" font-family="Microsoft YaHei, sans-serif" font-weight="bold">
        <text x="700" y="130" fill="{trim}" font-size="38" letter-spacing="5">{escape(label)} · SP</text>
        <text x="700" y="246" fill="{text}"
              font-size="{88 if len(name) > 6 else 101}" letter-spacing="4">{name}</text>
      </g>""",
    )


def _border(spec: SPBand) -> str:
    # 64 像素九宫切片，四角固定，中段只拉伸平行饰线。
    ink, light = _PALETTES[spec.band]
    corner = f"""
      <path d="M5 96V5H96" fill="none" stroke="{ink}" stroke-width="9"/>
      <path d="M9 96V9H96" fill="none" stroke="{spec.color}" stroke-width="6"/>
      <path d="M14 96V14H96M18 96V18H96" fill="none" stroke="#ddaf62" stroke-width="2"/>
      <path d="M1 1H60L34 18 23 23 18 34 1 60Z" fill="{ink}" stroke="url(#metal)" stroke-width="3"/>
      <path d="M8 8 45 18 28 28 18 45Z" fill="{light}" stroke="#fff2bf" stroke-width="2"/>
      <path d="M8 8 28 28 18 45Z" fill="{spec.color}"/>
      <use xlink:href="#star" transform="translate(39 39) scale(1.5)" fill="#e1a949"/>"""
    return _svg(spec, 192, 192, "".join(f'<g transform="rotate({a} 96 96)">{corner}</g>' for a in range(0, 360, 90)))


def _stage(spec: SPBand) -> str:
    ink, light = _PALETTES[spec.band]
    lamps = "".join(
        f'<circle cx="{i * 47}" cy="{82 - (12 - i) ** 2 / 2}" r="{4 if i % 3 else 7}" fill="#fff9c7"/>'
        for i in range(1, 24)
    )
    return _svg(
        spec,
        1128,
        410,
        f"""
      <defs><linearGradient id="sky" x1="0" x2="0" y1="0" y2="1">
        <stop stop-color="{spec.color}" stop-opacity=".66"/>
        <stop offset=".46" stop-color="{spec.color}" stop-opacity=".18"/>
        <stop offset="1" stop-color="{spec.color}" stop-opacity="0"/>
      </linearGradient></defs>
      <path fill="url(#sky)" d="M0 0H1128V410H0Z"/>
      <ellipse cx="310" cy="60" rx="465" ry="187" fill="url(#glow)" opacity=".55"/>
      <ellipse cx="980" cy="42" rx="265" ry="220" fill="url(#glow)" opacity=".47"/>
      <path fill="#fff" opacity=".29" d="M95 0H135L510 345H170ZM985 0H1018L932 348H565ZM776 0H816L655 340H490Z"/>
      <path fill="none" d="M0 10Q564 154 1128 10" stroke="{ink}" stroke-width="1.5" opacity=".28"/>
      {lamps}{_stars(1128, 248, 50, "#fff")}
      <g transform="translate(587 7) scale(1.45)">
        <circle cx="50" cy="50" r="47" stroke="#fff6ce" stroke-width="2" fill="{ink}" fill-opacity=".2"/>
        <use xlink:href="#crest" transform="translate(8 8) scale(.84)" color="#fff7da"/>
      </g>
      <path d="M0 217Q388 96 673 170T1128 103" fill="none" stroke="#fff" stroke-width="3" opacity=".6"/>
      <path d="M0 205Q388 86 673 160T1128 93" fill="none" stroke="#fff" stroke-width="1.5" opacity=".85"/>""",
    )


def _poster(spec: SPBand) -> str:
    ink, light = _PALETTES[spec.band]
    return _svg(
        spec,
        480,
        600,
        f"""
      <rect x="5" y="5" width="470" height="590" rx="46" fill="url(#silk)" stroke="url(#metal)" stroke-width="10"/>
      <rect x="23" y="23" width="434" height="554" rx="32" fill="none" stroke="url(#metal)" stroke-width="4"/>
      <path fill="{light}" opacity=".23" d="M47 25H78L370 572H236ZM414 25H440L303 572H84Z"/>
      <ellipse cx="240" cy="289" rx="238" ry="278" fill="url(#glow)" opacity=".7"/>
      {_stars(480, 600, 46, "#fff9d2")}
      <circle cx="240" cy="275" r="156" fill="{ink}" fill-opacity=".62" stroke="url(#metal)" stroke-width="5"/>
      <circle cx="240" cy="275" r="142" fill="none" stroke="{light}" stroke-dasharray="4 10" stroke-width="5"/>
      <use xlink:href="#crest" transform="translate(105 140) scale(2.7)" color="#fff3c9"/>
      <text x="240" y="515" text-anchor="middle" font-family="Arial" font-size="50" letter-spacing="8"
            font-weight="bold" fill="#fff7ce">SP LIVE</text>""",
    )


@lru_cache(maxsize=30)
def stage_art(band: str, kind: str) -> tuple[str, str, str]:
    """仅缓存已登记的舞台图，返回横牌或封面、可伸缩边框、背景。"""
    spec = SP_BANDS[band]
    if kind == "frame":
        return _poster(spec), _border(spec), _stage(spec)
    return _plate(spec, kind == "badge"), "", ""
