"""「九点四十七分」的星轨双景。仅使用固定的矢量图形与登记名。"""

from __future__ import annotations

from base64 import b64encode
from functools import lru_cache
from html import escape
from typing import Any

from ..domain.mirror_outfits import MIRROR_SETS

KEY = "mirror-clock"
_SPEC = MIRROR_SETS["clock"]
_INK, _LIGHT = "#2d235e", "#96e9dd"


def register(data: dict[str, Any]) -> None:
    data["themes"][KEY] = {"color": _SPEC.color}
    for kind in ("title", "badge", "frame"):
        data["entries"].append({
            "id": f"{kind}-{KEY}", "kind": kind, "theme": KEY, "name": getattr(_SPEC, kind),
            "emblem": "clock", "stage_band": KEY, "stage_achievement": _SPEC.achievement,
        })


def _svg(width: int, height: int, body: str) -> str:
    text = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"
      viewBox="0 0 {width} {height}">
      <defs>
        <linearGradient id="brass" x1="0" x2=".23" y1="0" y2="1">
          <stop stop-color="#fff6cb"/><stop offset=".29" stop-color="#f6be54"/>
          <stop offset=".55" stop-color="#fff7ce"/><stop offset="1" stop-color="#d87b31"/>
        </linearGradient>
        <linearGradient id="dusk" x1="0" x2="0" y1="0" y2="1">
          <stop stop-color="#241945"/><stop offset=".55" stop-color="#544291"/>
          <stop offset="1" stop-color="#9874ac" stop-opacity="0"/>
        </linearGradient>
        <linearGradient id="dawn" x1="0" x2="0" y1="0" y2="1">
          <stop stop-color="#8de0df"/><stop offset=".38" stop-color="#fff2bf"/>
          <stop offset="1" stop-color="#fff2e5" stop-opacity="0"/>
        </linearGradient>
        <radialGradient id="glow"><stop stop-color="#ffe3a2"/>
          <stop offset="1" stop-color="#ffdb99" stop-opacity="0"/></radialGradient>
        <path id="star" d="M0 -10Q1 -1 8 0Q1 1 0 10Q-1 1 -8 0Q-1 -1 0 -10Z"/>
      </defs>{body}</svg>"""
    return "data:image/svg+xml;base64," + b64encode(text.encode()).decode("ascii")


def _stars(width: int, height: int, count: int) -> str:
    return "".join(
        f'<use href="#star" fill="#fffbe4" transform="translate({(i * 271) % width} '
        f'{(i * i * 39 + 73 * i) % height}) scale({.34 + .24 * (i % 4):.2f})"/>'
        for i in range(1, count + 1)
    )


# 表盘中心为原点，时针 293.5°、分针 282°。表盘下侧给数字留空。
_TICKS = "".join(f'<path transform="rotate({i})" d="M0 -39V-33"/>' for i in range(0, 360, 30))
_DIAL = f"""
  <circle r="54" fill="#934f35" stroke="url(#brass)" stroke-width="7"/>
  <circle r="48" fill="#fff6d9" stroke="#eca748" stroke-width="4"/>
  <g stroke="#985337" stroke-width="3">{_TICKS}</g>
  <path d="M0 0V-22" transform="rotate(293.5)" stroke="#332661" stroke-width="7" stroke-linecap="round"/>
  <path d="M0 0V-34" transform="rotate(282)" stroke="#d47a2b" stroke-width="4" stroke-linecap="round"/>
  <circle r="4" fill="#edab41" stroke="#7c412d" stroke-width="2"/>
  <text y="24" text-anchor="middle" fill="#423275" font-family="Arial" font-size="22" font-weight="bold">9:47</text>"""
_BOW = """
  <path d="M0 0Q-39 -35 -39 -12Q-45 28 0 6Q43 28 39 -12Q39 -35 0 0Z"
        fill="#83ded2" stroke="#397b88" stroke-width="3"/>
  <path d="M-25 -9 -4 1 25 -9" stroke="#dbfff5" stroke-width="4" fill="none"/>
  <circle r="10" fill="url(#brass)" stroke="#cc7636" stroke-width="2"/>"""
_PIG = """
  <path d="M-46 -11Q-64 -55 -46 -53L-19 -35H20L46 -53Q66 -59 47 -8"
        fill="#ffa29c" stroke="#cc6863" stroke-width="4"/>
  <ellipse rx="52" ry="43" fill="#ffcebb" stroke="#fff0d7" stroke-width="4"/>
  <path d="M-54 -16Q-42 -58 0 -47Q38 -59 54 -16Q24 -12 9 -32Q-13 -8 -34 -15L-29 -26Q-45 -10 -54 -16"
        fill="#8ddbd3" stroke="#55acae" stroke-width="2"/>
  <ellipse cx="-26" cy="0" rx="6" ry="8" fill="#302457"/>
  <path d="M19 0Q26 -9 33 0" stroke="#302457" stroke-width="6" stroke-linecap="round" fill="none"/>
  <ellipse cy="14" rx="21" ry="14" fill="#f56f84"/>
  <g fill="#813551"><ellipse cx="-7" cy="14" rx="3" ry="5"/><ellipse cx="7" cy="14" rx="3" ry="5"/></g>
  <g fill="#ff9b97"><ellipse cx="-34" cy="13" rx="8" ry="4"/><ellipse cx="34" cy="13" rx="8" ry="4"/></g>"""


def _plate(kind: str) -> str:
    badge = kind == "badge"
    fill, text, trim = ("#fff8d8", _INK, "#735031") if badge else (_INK, "#fff", _LIGHT)
    shape = "M185 38H1062Q1062 105 1155 125V235Q1062 255 1062 322H185A142 142 0 0 1 185 38Z"
    return _svg(1200, 360, f"""
      <path d="{shape}" stroke="{_INK}" stroke-width="23" fill="{fill}"/>
      <path d="{shape}" stroke="url(#brass)" stroke-width="13" fill="none"/>
      <path d="M300 72H1012M300 288H1012" stroke="{trim}" stroke-width="3" fill="none"/>
      <ellipse cx="189" cy="180" rx="170" ry="146" fill="url(#glow)" opacity=".6"/>
      <circle cx="194" cy="180" r="158" fill="{_INK}" stroke="url(#brass)" stroke-width="10"/>
      <circle cx="194" cy="180" r="137" fill="none" stroke="{_LIGHT}" stroke-dasharray="3 11" stroke-width="5"/>
      <g transform="translate(194 164) scale(2.05)">{_DIAL if badge else _PIG}</g>
      <g transform="translate(194 292) scale(2.15)">{_BOW}</g>
      <use href="#star" transform="translate(1052 179) scale(4)" fill="url(#brass)"/>
      <g text-anchor="middle" font-family="Microsoft YaHei,sans-serif" font-weight="bold">
        <text x="683" y="134" font-size="43" letter-spacing="6" fill="{trim}">{escape(_SPEC.theme)}</text>
        <text x="683" y="258" font-size="112" letter-spacing="6" fill="{text}">{escape(getattr(_SPEC, kind))}</text>
      </g>""")


def _border() -> str:
    # 64px 九宫切片，四角放固定星轨齿轮，拉伸段只留平行饰线。
    arm = """
      <path d="M7 96V7H96" fill="none" stroke="#2f235c" stroke-width="13"/>
      <path d="M11 96V11H96M18 96V18H96" fill="none" stroke="#ffe1a2" stroke-width="3"/>
      <circle cx="31" cy="31" r="25" stroke="#f6bc54" stroke-width="8" stroke-dasharray="9 7" fill="#302553"/>
      <circle cx="31" cy="31" r="20" stroke="url(#brass)" stroke-width="4" fill="none"/>
      <use href="#star" transform="translate(31 31) scale(1.8)" fill="#9af3de"/>"""
    return _svg(192, 192, "".join(f'<g transform="rotate({a} 96 96)">{arm}</g>' for a in range(0, 360, 90)))


def _poster() -> str:
    return _svg(480, 600, f"""
      <rect x="8" y="8" width="464" height="584" rx="55" fill="{_INK}" stroke="url(#brass)" stroke-width="14"/>
      <rect x="26" y="26" width="428" height="548" rx="37" fill="none" stroke="{_LIGHT}" stroke-width="3"/>
      <g transform="translate(33 42)">{_stars(410, 480, 64)}</g>
      <ellipse cx="240" cy="251" rx="220" ry="245" fill="url(#glow)"/>
      <circle cx="240" cy="112" r="36" stroke="url(#brass)" stroke-width="14" fill="none"/>
      <g transform="translate(240 275) scale(2.8)">{_DIAL}</g>
      <g transform="translate(240 439) scale(3.1)">{_BOW}</g>
      <text x="240" y="543" text-anchor="middle" font-size="47" fill="#fff7de"
       font-weight="bold" font-family="Microsoft YaHei,sans-serif">{escape(_SPEC.frame)}</text>""")


def _sky(day: bool) -> str:
    sun = """
      <circle cx="439" cy="49" r="40" fill="#fff3b7"/>
      <path d="M-20 119Q9 45 99 88Q128 -8 239 68Q310 44 364 112Q496 79 526 157H-20Z" fill="#fff" opacity=".8"/>
      <path d="M725 150Q738 67 836 89Q876 -3 965 50Q1050 -1 1150 88V150Z" fill="#fff" opacity=".82"/>"""
    moon = """
      <path d="M786 26A39 39 0 1 1 746 91A36 36 0 0 0 786 26" fill="#ffedaf"/>
      <path d="M285 23 367 67 467 32 509 76 404 102 367 67" stroke="#9dded6" stroke-width="2"
            stroke-dasharray="6 4" fill="none"/>
      <g fill="#a5f5ea"><use href="#star" x="367" y="67"/><use href="#star" x="467" y="32"/>
        <use href="#star" x="509" y="76"/><use href="#star" x="404" y="102"/></g>"""
    return _svg(1128, 390, f"""
      <path fill="url(#{'dawn' if day else 'dusk'})" d="M0 0H1128V390H0Z"/>
      <ellipse cx="621" cy="75" rx="316" ry="186" fill="url(#glow)" opacity=".66"/>
      {_stars(1128, 245, 52)}{sun if day else moon}
      <path d="M26 176Q615 -36 1118 148M22 189Q615 -28 1114 161" stroke="#ffecb3" fill="none" stroke-width="2"/>
      <g transform="translate(625 61) scale(.93)">{_DIAL}</g>
      <g transform="translate(625 108) scale(.96)">{_BOW}</g>""")


def _town() -> str:
    roofs = []
    for i in range(24):
        top = 128 + i * 19 % 59
        windows = "".join(
            f"M{x} {y}h6v10h-6Z" for x in (7, 20, 33) for y in range(top + 9, 217, 22) if (x * i + y) % 3
        )
        roofs.append(f"""<g transform="translate({47 * i} 0)">
          <path d="M0 240V{top}l23 -25 24 25V240Z" fill="{'#44386d' if i % 2 else '#251f4d'}"/>
          <path d="M0 {top}l23 -25 24 25" fill="none" stroke="#ecc483" stroke-width="3"/>
          <path d="{windows}" fill="{'#ffe3a6' if i % 3 else '#95d8d9'}"/></g>""")
    tower = """
      <path d="M-50 220V105H50V220Z" fill="#342269" stroke="#ffce81" stroke-width="3"/>
      <path d="M-63 120 0 31 63 120Z" fill="#6c548f" stroke="#fed990" stroke-width="4"/>
      <path d="M0 35V12" stroke="#ffe9aa" stroke-width="4"/>
      <use href="#star" x="0" y="13" fill="#fff2b7"/>
      <path d="M-27 175V207M0 175V207M27 175V207" stroke="#88dacc" stroke-width="10"/>"""
    return _svg(1128, 300, f"""
      <ellipse cx="564" cy="192" rx="581" ry="178" fill="url(#glow)" opacity=".7"/>
      {_stars(1128, 160, 37)}{''.join(roofs)}
      <g transform="translate(564 0)">{tower}</g>
      <g transform="translate(564 127) scale(.77)">{_DIAL}</g>
      <path d="M0 225Q300 171 564 225Q870 170 1128 225V300H0Z" fill="#201b43"/>
      <path d="M0 225Q300 171 564 225Q870 170 1128 225" stroke="#f4cc8b" stroke-width="3" fill="none"/>""")


@lru_cache(maxsize=1)
def scene() -> dict[str, str]:
    rail = """
      <path d="M24 0Q-3 90 24 180T24 360" fill="none" stroke="#a0e4df" stroke-width="2"/>
      <use href="#star" x="14" y="90" fill="#f8dd9f"/>
      <use href="#star" x="33" y="270" fill="#f8dd9f"/>"""
    wings = _svg(1128, 360, f"""
      <rect width="1128" height="360" fill="#3c336b"/>
      <ellipse cx="564" cy="180" rx="529" ry="240" fill="url(#glow)" opacity=".45"/>
      {_stars(1128, 360, 37)}{rail}<g transform="translate(1128 0) scale(-1 1)">{rail}</g>""")
    return {
        "upper": _sky(False), "wings": wings, "foot": _town(), "ink": _INK, "light": _LIGHT,
        "group": "奇镜", "theme": _SPEC.theme, "mascot": _SPEC.pig,
        "day_label": "晨光、云海与黄铜怀表", "night_label": "月下星轨与灯火钟楼",
    }


@lru_cache(maxsize=3)
def art(kind: str) -> tuple[str, str, str]:
    if kind == "frame":
        return _poster(), _border(), _sky(True)
    if kind not in ("title", "badge"):
        raise KeyError(kind)
    return _plate(kind), "", ""
