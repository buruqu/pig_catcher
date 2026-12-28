"""云端存档点。贴纸与两套背景共用定稿的本地透明 PNG，未登记的素材不参与渲染。"""

from base64 import b64encode
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..domain.achievements import ALICE_ACHIEVEMENT, ALICE_OUTFIT, ALICE_THEME

KEY = ALICE_ACHIEVEMENT.achievement_id
_INK, _BLUE, _ICE = "#102058", "#3267d9", "#76f6ff"


_ASSETS = Path(__file__).resolve().with_name("mirror_art")
_STICKERS = {
    "title": "alice_title.png", "badge": "alice_badge.png",
    "salute": "alice_salute.png", "play": "alice_play.png",
}


def _png(kind: str) -> str:
    path = _ASSETS / _STICKERS[kind]
    if path.resolve() != path or not 0 < path.stat().st_size <= 2 * 1024 * 1024:
        raise ValueError("奇镜贴纸路径或大小无效")
    payload = path.read_bytes()
    if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("奇镜贴纸须为 PNG")
    return "data:image/png;base64," + b64encode(payload).decode("ascii")


def _header_portrait(source: str) -> str:
    # 共享猪卡的 126px 页眉和媒体坐标。只使用昵称和右侧信息之间的独立区域。
    return f"""<image x="548" y="8" width="170" height="112" preserveAspectRatio="xMidYMid meet"
                      href="{source}"/>"""


def register(data: dict[str, Any]) -> None:
    data["themes"][KEY] = {"color": _BLUE}
    for kind, name in ALICE_OUTFIT.items():
        data["entries"].append({
            "id": f"{kind}-{KEY}", "kind": kind, "theme": KEY, "name": name, "emblem": "save-crystal",
            "stage_band": KEY, "stage_achievement": ALICE_ACHIEVEMENT.name,
        })


# 图标在整数网格上对齐。星位、亮灯窗口和电路均固定，切换底图不改变内容区尺寸。
_HEART = """
  <path fill="#8c316d" d="M1 0H4V1H5V0H8V1H9V4H8V5H7V6H6V7H5V8H4V7H3V6H2V5H1V4H0V1H1Z"/>
  <path fill="#ff6296" d="M1 1H4V2H5V1H8V4H7V5H6V6H5V7H4V6H3V5H2V4H1Z"/>
  <path fill="#ffe7f5" d="M2 1H4V2H3V3H2Z"/>"""
_CRYSTAL = """
  <path d="M0 -60 36 -16 0 58 -36 -16Z" fill="#8cfbff" stroke="#e3fcff" stroke-width="4"/>
  <path d="M0 -58 12 -15 0 58 -12 -15Z" fill="#f0fffe"/>
  <path d="M0 -58 35 -16 12 -15Z" fill="#40cdff"/>
  <path d="M-35 -16 -12 -15 0 58Z" fill="#49a2ff"/><path d="M35 -16 12 -15 0 58Z" fill="#6b72fd"/>"""
_CLOUD = """
  <path d="M0 44H18V22H46V8H86V0H130V14H146V32H172V50H194V68H0Z" fill="#fff"/>
  <path d="M0 66H194V59H146V49H122V58H44V53H0Z" fill="#cde8ff"/>"""


def _svg(width: int, height: int, body: str) -> str:
    raw = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"
        viewBox="0 0 {width} {height}">
      <defs>
        <linearGradient id="night" x1="0" y1="0" x2="0" y2="1">
          <stop stop-color="#0c1442"/><stop offset=".72" stop-color="#2245a4"/>
          <stop offset="1" stop-color="#6059db"/>
        </linearGradient>
        <radialGradient id="light">
          <stop stop-color="#6bf6ff" stop-opacity=".9"/><stop offset="1" stop-color="#49ceff" stop-opacity="0"/>
        </radialGradient>
      </defs>{body}</svg>"""
    return "data:image/svg+xml;base64," + b64encode(raw.encode()).decode("ascii")


def _sparks(width: int, height: int, count: int) -> str:
    return "".join(
        f'<path transform="translate({(i * 173) % width} {(i * i * 23 + 41 * i) % height}) scale({i % 3 + 1})" '
        'fill="#ecffff" d="M-1 -3H1V-1H3V1H1V3H-1V1H-3V-1H-1Z"/>'
        for i in range(1, count + 1)
    )


def _border() -> str:
    corner = """
      <path d="M0 96V0H96V15H15V96Z" fill="#173d8f"/>
      <path d="M5 96V5H96V11H11V96Z" fill="#83f2ff"/>
      <path d="M6 6H54V16H44V26H34V36H24V46H14V56H6Z" fill="#4086ed"/>
      <path d="M9 9H31V31H9Z" fill="#f8ffff"/><path d="M14 14H26V26H14Z" fill="#ff74a1"/>
      <path d="M42 42H52V52H42Z" fill="#59dcff"/>"""
    return _svg(192, 192, "".join(f'<g transform="rotate({a} 96 96)">{corner}</g>' for a in range(0, 360, 90)))


def _poster() -> str:
    return _svg(480, 600, f"""
      <path d="M28 8H452V30H472V570H450V592H28V570H8V30H28Z" fill="#82ebff" stroke="#194284" stroke-width="10"/>
      <path d="M34 32H446V494H34Z" fill="url(#night)"/>
      <path fill="#153672" d="M103 515H377V600H103Z"/>
      <path stroke="#ffdc7a" stroke-width="18" stroke-dasharray="15 10" d="M126 557H358"/>
      <ellipse cx="240" cy="233" rx="204" ry="201" fill="url(#light)"/>
      <g transform="translate(34 36)">{_sparks(410, 383, 33)}</g>
      <g transform="translate(240 216) scale(1.95)">{_CRYSTAL}</g>
      <path d="M114 354 240 326 366 354 240 384Z" stroke="#61eaff" stroke-width="5" fill="none"/>
      <text x="240" y="462" font-size="53" font-weight="bold" text-anchor="middle" fill="#fff"
        font-family="Consolas,monospace" letter-spacing="3">SAVE 01</text>""")


def _classic(portrait: str = "") -> str:
    hearts = "".join(f'<g transform="translate({x} 46) scale(4)">{_HEART}</g>' for x in (752, 798, 844))
    clouds = "".join(
        f'<g transform="translate({x} {y}) scale({s})">{_CLOUD}</g>'
        for x, y, s in ((-40, 104, 1.15), (284, 36, .72), (469, 138, .94), (801, 80, 1.3), (1037, 26, .72))
    )
    return _svg(1128, 410, f"""
      <defs><linearGradient id="day" x1="0" y1="0" x2="0" y2="1">
        <stop stop-color="#8bdcff"/><stop offset=".65" stop-color="#e2f4ff"/>
        <stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient></defs>
      <path d="M0 0H1128V410H0Z" fill="url(#day)"/>{_sparks(1128, 192, 39)}{clouds}
      <path fill="#fff" opacity=".91" d="M744 36H890V44H898V82H890V90H744V82H736V44H744Z"/>{hearts}
      <ellipse cx="633" cy="70" rx="136" ry="83" fill="url(#light)"/>
      {_header_portrait(portrait) if portrait else ""}""")


def _skyline() -> str:
    towers = []
    for i in range(24):
        x, top = i * 47, 66 + (i * 83 + i * i * 5) % 92
        if 9 <= i <= 14:
            top += 70
        lamps = "".join(
            f"M{j * 10 + 6} {y}h5v5h-5Z" for j in range(4) for y in range(top + 10, 211, 16)
            if (j * 7 + y // 16 + i) % 4 == 1
        )
        towers.append(f"""<g transform="translate({x} 0)">
          <path d="M0 230V{top}H45V230Z" fill="{'#153581' if i % 2 else '#0a204f'}"/>
          <path d="M0 211V{top}H45" fill="none" stroke="#64d8fd" stroke-width="2"/>
          <path d="{lamps}" fill="{'#ff91df' if i % 3 else '#86ffef'}"/></g>""")
    return "".join(towers)


def _upper(portrait: str = "") -> str:
    return _svg(1128, 365, f"""
      <defs><linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">
        <stop stop-color="#151854"/><stop offset=".46" stop-color="#173385"/>
        <stop offset="1" stop-color="#274ac1" stop-opacity="0"/></linearGradient></defs>
      <path d="M0 0H1128V365H0Z" fill="url(#fade)"/>
      <ellipse cx="674" cy="91" rx="264" ry="165" fill="url(#light)"/>
      {_sparks(1128, 261, 47)}
      <g transform="translate(788 64) scale(.63)">{_CRYSTAL}</g>
      <path d="M394 88H484L500 72H536M724 72H754M824 72H884" stroke="#8be8ff" stroke-width="3" fill="none"/>
      <path d="M519 36H531V48H519ZM737 91H749V103H737Z" fill="#ff75b8"/>
      {_header_portrait(portrait) if portrait else ""}""")


@lru_cache(maxsize=1)
def scene() -> dict[str, str]:
    salute, play = _png("salute"), _png("play")
    rail = """
      <path d="M19 0V129L37 147V215L19 233V360" stroke="#5eedff" stroke-width="3" fill="none"/>
      <path d="M11 57H25V71H11ZM29 164H45V180H29ZM11 293H25V307H11Z" fill="#ebfaff"/>"""
    wings = _svg(1128, 360, f"""
      <defs><linearGradient id="wing"><stop stop-color="#081948"/><stop offset=".16" stop-color="#2855ae"/>
        <stop offset=".50" stop-color="#527cea"/><stop offset=".84" stop-color="#2855ae"/>
        <stop offset="1" stop-color="#081948"/></linearGradient></defs>
      <path d="M0 0H1128V360H0Z" fill="url(#wing)"/>{rail}<g transform="translate(1128 0) scale(-1 1)">{rail}</g>
      <g opacity=".48">{_sparks(1128, 360, 28)}</g>""")
    foot = _svg(1128, 300, f"""
      <ellipse cx="564" cy="171" rx="582" ry="170" fill="url(#light)"/>
      {_skyline()}<path d="M0 200H1128V300H0Z" fill="#0b1747"/>
      <path d="M0 202H1128M0 212H1128M0 225H1128" stroke="#3d87c4" stroke-width="2"/>
      <path d="M391 200 564 165 737 200 564 235Z" fill="#204095" stroke="#6af7fd" stroke-width="4"/>
      <g transform="translate(564 135)">{_CRYSTAL}</g>
      <g transform="translate(348 142) scale(4)">{_HEART}</g>
      <g transform="translate(744 142) scale(4)">{_HEART}</g>""")
    return {
        "upper": _upper(play), "wings": wings, "foot": foot, "ink": _INK, "light": _ICE,
        "salute": salute, "play": play, "preview_day": _classic(), "preview_night": _upper(),
        "group": "奇镜", "theme": ALICE_THEME, "mascot": ALICE_THEME,
    }


@lru_cache(maxsize=3)
def art(kind: str) -> tuple[str, str, str]:
    if kind == "frame":
        return _poster(), _border(), _classic(scene()["salute"])
    if kind not in ("title", "badge"):
        raise KeyError(kind)
    return _png(kind), "", ""
