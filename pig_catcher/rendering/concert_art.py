"""十团舞台的满幅布景。顶灯、侧幕和景深分别锚定，不按卡片长度拉伸。"""

from functools import lru_cache

from ..domain.sp_bands import SP_BANDS, SPBand
from ..domain.tour_catalog import THEMES_BY_ID
from .sp_cosmetics import _PALETTES, _stars, _svg


def _upper(spec: SPBand) -> str:
    ink, light = _PALETTES[spec.band]
    lights = "".join(
        f'<circle cx="{x}" cy="{47 - (x - 564) ** 2 / 8200:.2f}" r="{3 if i % 3 else 5}" fill="#ffe5a5"/>'
        for i, x in enumerate(range(18, 1128, 39))
    )
    return _svg(
        spec,
        1128,
        365,
        f"""
      <defs>
        <linearGradient id="sky" x1="0" x2="0" y1="0" y2="1">
          <stop stop-color="#100e29"/><stop offset=".48" stop-color="{ink}"/>
          <stop offset="1" stop-color="{spec.color}" stop-opacity="0"/>
        </linearGradient>
      </defs>
      <path fill="url(#sky)" d="M0 0H1128V365H0Z"/>
      <ellipse cx="728" cy="83" rx="370" ry="232" fill="url(#glow)" opacity=".5"/>
      <g fill="{light}" opacity=".12">
        <path d="M180 0H238L511 245H412Z M880 0H941L714 281H568Z M1062 0H1095L1032 270H912Z"/>
      </g>
      <path fill="none" stroke="#ffe1ae" opacity=".45" d="M0 8Q564 87 1128 8M0 1Q564 80 1128 1"/>
      {lights}
      <g opacity=".78">{_stars(1128, 283, 83, "#fff")}</g>
      <g transform="translate(708 72) scale(.80)" fill="none">
        <circle r="84" stroke="#ffe29e" stroke-dasharray="2 10" stroke-width="4"/>
        <circle r="71" stroke="#ffeabb" stroke-width="1.5"/>
        <circle r="65" fill="{ink}" stroke="url(#metal)" stroke-width="3"/>
        <ellipse rx="163" ry="29" transform="rotate(-16)" stroke="#fff4bd" opacity=".6"/>
        <path d="M-240 0H-91M91 0H241" stroke="url(#metal)" opacity=".55"/>
        <use xlink:href="#crest" transform="translate(-54 -54) scale(1.08)" color="#ffe7ad"/>
        <use xlink:href="#star" transform="translate(112 -52) scale(1.9)" fill="#fff"/>
        <use xlink:href="#star" transform="translate(-106 51) scale(1.4)" fill="#fff"/>
      </g>
      <g opacity=".85" fill="{ink}" stroke="url(#metal)" stroke-width="3">
        <path d="M0 0H192Q136 51 0 89ZM0 77Q59 61 90 31Q57 89 0 149Z"/>
        <path d="M1128 0H936Q992 51 1128 89ZM1128 77Q1069 61 1038 31Q1071 89 1128 149Z"/>
      </g>""",
    )


def _wings(spec: SPBand) -> str:
    ink, light = _PALETTES[spec.band]
    return _svg(
        spec,
        1128,
        360,
        f"""
      <defs>
        <linearGradient id="wings">
          <stop stop-color="{ink}"/><stop offset=".055" stop-color="{spec.color}"/>
          <stop offset=".25" stop-color="{light}" stop-opacity=".25"/>
          <stop offset=".75" stop-color="{light}" stop-opacity=".25"/>
          <stop offset=".945" stop-color="{spec.color}"/><stop offset="1" stop-color="{ink}"/>
        </linearGradient>
        <g id="rail">
          <path d="M19 0V360M26 0V360" stroke="#ffdc99" opacity=".65"/>
          <path d="M23 47 38 102 23 157 8 102ZM23 227 38 282 23 337 8 282Z"
                fill="{ink}" stroke="#ffe29e" stroke-width="2"/>
          <use xlink:href="#star" transform="translate(23 102) scale(1.4 2.5)" fill="#ffe5a0"/>
          <use xlink:href="#star" transform="translate(23 282) scale(1.4 2.5)" fill="#ffe5a0"/>
          <path d="M35 -12Q220 85 59 183T35 373" fill="none" stroke="#fff" stroke-opacity=".4" stroke-width="2"/>
        </g>
      </defs>
      <path fill="url(#wings)" d="M0 0H1128V360H0Z"/>
      <g opacity=".7">{_stars(1128, 360, 52, "#fff")}</g>
      <use xlink:href="#rail"/><use xlink:href="#rail" transform="translate(1128) scale(-1 1)"/>""",
    )


def _skyline(ink: str, light: str, equalizer: bool) -> str:
    blocks = []
    for i in range(48):
        h = 25 + (i * 43 + i**2 * 7) % 90
        x = i * 24
        if equalizer:
            blocks.append(f'<path d="M{x} 215V{215 - h}" stroke="{light}" stroke-width="18" stroke-dasharray="5 3"/>')
        else:
            blocks.append(f'<path d="M{x} 223V{212 - h}h27V223Z" fill="{ink}"/>')
            for j in range(1 + i % 3):
                blocks.append(
                    f'<path d="M{x + 4} {220 - h + 10 * j}h18" stroke="#ffd38c" '
                    'stroke-width="4" stroke-dasharray="5 3"/>'
                )
    return "".join(blocks)


def _garden(ink: str, light: str, band: str) -> str:
    shapes = []
    for i in range(15):
        x, h = 27 + 78 * i, 47 + ((i * 71) % 77)
        y = 219 - h
        shapes.append(f'<path d="M{x + 20} 229 Q{x - 21} 156 {x} {y}" fill="none" stroke="{ink}" stroke-width="4"/>')
        if band == "hhw":
            shapes.append(
                f'<ellipse cx="{x}" cy="{y}" rx="24" ry="32" fill="{light if i % 2 else "#ff7374"}"/>'
                f'<ellipse cx="{x - 8}" cy="{y - 12}" rx="5" ry="9" fill="#fff9dc"/>'
            )
        else:
            shapes.append(
                f'<use xlink:href="#crest" transform="translate({x - 34} {y - 34}) rotate({i * 34} 34 34) scale(.68)" '
                f'color="{light if i % 2 else "#ffe6ad"}"/>'
                f'<path d="M{x} 196 q-35 -1 -41 -32 q29 1 41 32 m0 -7q7 -37 41 -40 q-3 33 -41 40" fill="{ink}"/>'
            )
    return "".join(shapes)


def _scenery(spec: SPBand) -> str:
    ink, light = _PALETTES[spec.band]
    key = spec.band
    if key == "afterglow":
        return '<circle cx="721" cy="147" r="103" fill="#ffdd8c"/>' + _skyline(ink, light, False)
    if key == "ras":
        return (
            _skyline(ink, light, True)
            + '<path d="M0 168H211L285 127 365 168H474L512 95 550 202 610 60 646 168H1128" fill="none" '
            'stroke="#ecffda" stroke-width="3"/>'
        )
    if key in {"roselia", "pastel", "hhw"}:
        return _garden(ink, light, key)
    if key == "mygo":
        return f"""
        <circle cx="778" cy="116" r="70" fill="#fff5c2"/>
        <path d="M0 122 75 86 134 129 194 64 265 140 316 120 392 159 452 132 542 175
          728 170 827 134 928 77 989 132 1062 89 1128 130V249H0Z" fill="#6caaca"/>
        <path d="M125 125 194 64 239 112 201 94 184 107 177 94ZM872 110 928 77 970 116 925 96 909 106Z" fill="#dcf8ff"/>
        <path d="M0 114 114 165 197 139 292 178 561 163 773 186 891 151 922 158 1128 109V246H0Z" fill="#305b8f"/>
        <path d="M0 183Q328 145 685 179T1128 165V240H0Z" fill="{ink}"/>
        <path d="M350 180H580 M750 194H837 M730 203H870 M268 200H432 M110 184H196" stroke="{light}" stroke-width="3"/>
        <g transform="translate(960 119) scale(.94)"><use xlink:href="#crest" color="#ffe3a6"/></g>"""
    if key == "mujica":
        return f"""
        <path d="M640 41A87 87 0 1 0 745 148A84 84 0 0 1 640 41Z" fill="#ffedc7"/>
        <path d="M0 0Q173 132 340 94Q136 238 0 163ZM1128 0Q955 132 788 94Q992 238 1128 163Z"
              fill="{ink}" stroke="#efba86" stroke-width="3"/>
        """ + "".join(
            f'<path d="M{x} 0V{y}" stroke="#fff2cc"/>'
            f'<use xlink:href="#crest" transform="translate({x - 45} {y - 24}) scale(.9)" color="#ffdcad"/>'
            for x, y in [(127, 138), (328, 126), (859, 160), (999, 83)]
        )
    if key == "yumemita":
        return "".join(
            f'<g transform="translate({x} {110 + (i % 3) * 22}) scale(.67)">'
            f'<use xlink:href="#crest" color="{light}"/></g>'
            f'<path d="M{x} 196h43v-20h36v20h40v24H{x}Z" fill="{ink}"/>'
            for i, x in enumerate(range(12, 1128, 112))
        )
    if key == "morfonica":
        return "".join(
            f'<use xlink:href="#crest" transform="translate({x} {y}) rotate({angle} 50 50) scale({size})" '
            f'color="{light if i % 2 else "#fff2c9"}"/>'
            for i, (x, y, angle, size) in enumerate(
                (
                    (50, 66, 20, 1),
                    (240, 114, -16, 0.7),
                    (410, 43, 11, 1.37),
                    (692, 113, 24, 0.55),
                    (811, 72, -18, 1.21),
                    (991, 115, 13, 0.69),
                )
            )
        )
    return "".join(
        f'<path d="M{x + 180} 0L{x} {y}" stroke="#fff5c9" stroke-width="3"/>'
        f'<use xlink:href="#crest" transform="translate({x - 40} {y - 40}) rotate({x} 40 40) scale(.8)" '
        'color="#ffe39e"/>'
        for x, y in [(91, 103), (224, 148), (401, 76), (512, 158), (732, 120), (927, 92), (1047, 164)]
    )


@lru_cache(maxsize=10)
def concert(band: str) -> dict[str, str]:
    spec = SP_BANDS[band]
    ink, light = _PALETTES[band]
    foot = _svg(
        spec,
        1128,
        300,
        f"""
      <defs>
        <linearGradient id="dusk" x1="0" y1="0" x2="0" y2="1">
          <stop stop-color="{spec.color}" stop-opacity="0"/><stop offset=".34" stop-color="{spec.color}"/>
          <stop offset=".76" stop-color="{ink}"/><stop offset="1" stop-color="#17132d"/>
        </linearGradient>
      </defs>
      <path fill="url(#dusk)" d="M0 0H1128V300H0Z"/>
      <ellipse cx="700" cy="176" rx="585" ry="153" fill="url(#glow)" opacity=".75"/>
      {_stars(1128, 212, 68, "#fff6c4")}
      {_scenery(spec)}
      <path d="M0 178Q171 156 398 194T816 190Q1011 152 1128 184V300H0Z" fill="{ink}" opacity=".53"/>
      <path d="M0 214Q243 178 550 213T1128 199V300H0Z" fill="{ink}" stroke="url(#metal)" stroke-width="3"/>
      <path d="M0 183Q268 260 584 206T1128 207" stroke="#ffe0aa" opacity=".84" fill="none" stroke-width="2"/>
      <path d="M0 187Q268 264 584 210T1128 211" stroke="#ffdf92" stroke-width="3" stroke-dasharray="2 12" fill="none"/>
      <g transform="translate(0 132)">{_stars(1128, 104, 56, "#fff")}</g>
    """,
    )
    return {
        "upper": _upper(spec),
        "wings": _wings(spec),
        "foot": foot,
        "ink": ink,
        "light": light,
        "group": THEMES_BY_ID[band].band_name,
        "theme": spec.theme,
        "mascot": spec.pig_name,
    }
