"""生日贺卡只展示已登记的猪和离线烘焙的蛋糕，同日成员各有一份。"""

import asyncio
import hashlib
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

from pig_catcher.domain.birthday_copy import greeting
from pig_catcher.domain.birthdays import BIRTHDAYS
from pig_catcher.domain.errors import RenderError
from pig_catcher.rendering.birthday import birthday_cake_path, render_birthday
from pig_catcher.rendering.birthday_palette import STYLES
from pig_catcher.rendering.renderer import PigCatcherRenderer

from .helpers import FakeRender
from .test_rendering import _options


def test_all_cakes_are_distinct_transparent_and_uncropped():
    assert len(BIRTHDAYS) == 60 and STYLES.keys() == BIRTHDAYS.keys()
    fingerprints = set()
    for identity in BIRTHDAYS:
        path = birthday_cake_path(identity)
        assert path == Path(__file__).parents[1] / "pig_catcher/rendering/birthday_art" / f"{identity}.png"
        with Image.open(path) as image:
            assert image.format == "PNG" and image.mode == "RGBA" and image.size == (800, 800)
            alpha = image.getchannel("A")
            assert alpha.getextrema() == (0, 255)
            left, top, right, bottom = alpha.getbbox()
            assert 0 < left < 100 and 0 < top < 160 and 700 < right < 800 and 700 < bottom < 800
            fingerprints.add(hashlib.sha256(image.tobytes()).digest())
    assert len(fingerprints) == len(BIRTHDAYS)
    with pytest.raises(ValueError, match="未登记"):
        birthday_cake_path("../aya")


def _card(*keys: str, message: str | None = None):
    members = tuple(BIRTHDAYS[key] for key in keys)
    if message is None:
        message = greeting(date(2026, members[0].month, members[0].day), members)
    capture = FakeRender()
    # 这里用同尺寸图替代外部立绘。真实立绘另由 build_birthday_preview 离线实测。
    asyncio.run(render_birthday(
        PigCatcherRenderer(capture, _options()),
        birthdays=members,
        pig_paths={key: birthday_cake_path(key) for key in keys},
        message=message,
    ))
    html, _ = capture.calls[0]
    assert html.count('<img class=') == html.count('src="data:image/') == 2 * len(members)
    assert "全群玩家直接到账，今天首次加入也有份" in html and "无需转发" in html
    command = "/吃菜 生日蛋糕" if len(members) > 1 else f"/吃菜 {members[0].cake_name}"
    assert command in html and "10 次" in html and "2%" in html
    for person in members:
        assert person.pig_name in html and person.cake_name in html
    return html


def test_aya_full_greeting_and_sanitized_custom_message():
    html = _card("aya")
    assert "丸山彩，生日快乐！" in html and "12.27" in html
    assert "PP团 SP·闪耀偶像猪" in html and "彩彩生日蛋糕" in html and "彩色应援" not in html
    assert "劈瓦劈瓦" in html and "彩彩，生日快乐！" in html
    custom = _card("aya", message="第一句\n<script>坏文本</script>")
    assert "<p>第一句</p>" in custom and "&lt;script&gt;" in custom and "<script>" not in custom


def test_twins_get_both_rewards_and_both_encounters():
    html = _card("hina", "sayo")
    assert "日菜生日蛋糕" in html and "纱夜生日蛋糕" in html
    assert "冰川日菜、冰川纱夜" in html and "03.20" in html
    assert "PP团 SP·闪耀偶像猪" in html and "R团 SP·苍蓝蔷薇猪" in html
    assert "日菜、纱夜，生日快乐！" in html and html.count("×1") == 4


@pytest.mark.parametrize("key", ["hotaru", "raika"])
def test_other_bands_show_random_sp(key):
    assert "随机乐队 SP" in _card(key)


def test_invalid_dates_and_missing_art_are_not_sent():
    render = FakeRender()
    renderer = PigCatcherRenderer(render, _options())
    aya = BIRTHDAYS["aya"]
    for invalid in ((), (aya, aya), (aya, BIRTHDAYS["hina"]), (replace(aya, day=1),)):
        with pytest.raises(ValueError, match="贺图"):
            asyncio.run(render_birthday(renderer, birthdays=invalid, pig_paths={}))
    with pytest.raises(RenderError, match="缺少偶像猪"):
        asyncio.run(render_birthday(renderer, birthdays=(aya,), pig_paths={}))
    assert not render.calls
