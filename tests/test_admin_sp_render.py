"""猪管 SP 发放：单条收据、真实首获、混合发放和静态回退。"""

import json
from base64 import b64decode
from io import BytesIO

import pytest
from PIL import Image

from pig_catcher.domain.enums import ReceiptSendStatus
from pig_catcher.domain.models import CommandReceipt
from pig_catcher.domain.sp_bands import SP_BANDS
from pig_catcher.domain.sp_desserts import SP_DESSERTS
from pig_catcher.rendering.renderer import PigCatcherRenderer

from .helpers import FakeRender, png_base64
from .test_rendering import _options


def make_receipt(bands, first, *, name="小麦和星星"):
    grants = []
    for i, band in enumerate(bands, 1):
        item = {
            "band": band,
            "short_code": f"SP00AB{i:02d}",
            "pig_instance_id": f"internal-{i}",
            "first": band in first,
        }
        if item["first"]:
            item["dessert"] = {"name": SP_DESSERTS[band].name, "short_code": f"FD00CD{i:02d}"}
        grants.append(item)
    result = {"target_display_name": name, "target_player_id": "private-player", "grants": grants}
    return CommandReceipt(
        "receipt",
        "key",
        "scope",
        "operator",
        "猪管发SP",
        "fingerprint",
        "admin-sp-grant",
        "grant",
        json.dumps(result, ensure_ascii=False),
        "已送达",
        ReceiptSendStatus.PENDING,
        "今天",
        "今天",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("debut", [True, False])
async def test_single_stage_identifies_grant_and_never_reissues_first_gifts(debut):
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    receipt = make_receipt(["mygo"], ["mygo"] if debut else [], name="<小麦> & 朋友")
    card = await renderer.render_admin_sp_grant(receipt)
    assert len(cap.calls) == 1
    html, options = cap.calls[0]
    assert not options["allow_network"]
    assert "&lt;小麦&gt; &amp; 朋友" in html and "private-player" not in html and "internal-" not in html
    assert "SP·迷星企鹅猪" in html and "#SP00AB01" in html
    for gift in ("首次获得", "迷星企鹅蓝盐冰淇淋", "#FD00CD01", "迷星企鹅之证", "替星星写诗的人", "解锁成就"):
        assert (gift in html) is debut
    assert ("再次获得" in html) is not debut
    assert card.mime_type == "image/gif" and card.byte_length < 7 * 1024 * 1024
    assert card.loop_count == (None if debut else 0)
    with Image.open(BytesIO(b64decode(card.image_base64))) as gif:
        assert gif.n_frames > 1
        gif.seek(1)
        assert gif.tile[0][1] == (40, 40, 456, 456)


@pytest.mark.asyncio
async def test_mixed_ten_bands_keep_all_codes_and_share_one_first_stage():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    first = {"mygo", "mujica"}
    card = await renderer.render_admin_sp_grant(make_receipt(SP_BANDS, first))
    assert card.is_animated and card.loop_count is None and card.byte_length < 7 * 1024 * 1024
    assert len(cap.calls) == 1
    html = cap.calls[0][0]
    assert html.count("data-stage=") == 1 and 'data-stage="mygo"' in html
    assert "新解锁 2 套乐队装扮" in html and html.count("再次获得") == 8
    for index, (band, spec) in enumerate(SP_BANDS.items(), 1):
        assert spec.pig_name in html and f"#SP00AB{index:02d}" in html
        assert (SP_DESSERTS[band].name in html) == (band in first)
        assert (f"#FD00CD{index:02d}" in html) == (band in first)


@pytest.mark.asyncio
async def test_animation_budget_falls_back_to_complete_static_receipt():
    cap = FakeRender()
    cap.result = {"image_base64": png_base64(width=1128, height=1532), "mime": "image/png"}
    renderer = PigCatcherRenderer(cap, _options(max_animation_bytes=1024))
    card = await renderer.render_admin_sp_grant(make_receipt(SP_BANDS, SP_BANDS))
    html = cap.calls[0][0]
    assert not card.is_animated and card.mime_type == "image/png"
    assert len(cap.calls) == 1 and html.count('data-band="') == 10
    assert all(dish.name in html for dish in SP_DESSERTS.values())
    assert "新解锁 10 套乐队装扮" in html
