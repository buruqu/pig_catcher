"""猪管奇镜赠礼的单张合辑、首获礼物、展示指令与静态回退。"""

import json
from base64 import b64decode
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image

from pig_catcher.domain.enums import ReceiptSendStatus
from pig_catcher.domain.errors import RenderError
from pig_catcher.domain.mirror_outfits import MIRROR_SETS
from pig_catcher.domain.mirrors import ALICE_DISH, MIRRORS
from pig_catcher.domain.models import CommandReceipt
from pig_catcher.rendering import admin_mirror_card as cards
from pig_catcher.rendering.renderer import PigCatcherRenderer

from .helpers import FakeRender, png_base64
from .test_rendering import _options


def make_receipt(keys, first, *, name="星野小麦"):
    grants = []
    for i, key in enumerate(keys, 1):
        grant = dict(
            key=key, mirror_key=key, name=MIRRORS[key].name, first=key in first, edition_number=i,
            short_code=f"PG00AB{i:02d}", pig_instance_id=f"internal-{i}",
        )
        if key == "alice" and key in first:
            grant["dessert"] = {"name": ALICE_DISH, "short_code": "FD00CD04"}
        grants.append(grant)
    result = dict(target_display_name=name, target_player_id="private-player:platform-id", grants=grants)
    return CommandReceipt(
        "receipt", "key", "scope", "operator", "pig-catcher.admin-grant-mirror", "fingerprint",
        "admin-mirror-grant", "audit", json.dumps(result, ensure_ascii=False), "已送达",
        ReceiptSendStatus.PENDING, "今天", "今天",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [True, False])
async def test_single_gift_debut_or_repeat(first):
    cap = FakeRender()
    receipt = make_receipt(["alice"], ["alice"] if first else [], name="<小麦> & 朋友")
    card = await PigCatcherRenderer(cap, _options()).render_admin_mirror_grant(receipt)
    assert len(cap.calls) == 1
    html, options = cap.calls[0]
    assert not options["allow_network"]
    assert "&lt;小麦&gt; &amp; 朋友" in html
    assert all(private not in html for private in ("private-player", "platform-id", "internal-", "PG00AB01"))
    for text in ("首次获得", ALICE_DISH, "#FD00CD04", "藏品美食", "解锁成就"):
        assert (text in html) is first
    assert ("再次获得" in html) is not first
    for text in (
        "/展示猪猪 爱丽丝猪#00000001", "/设置展示 猪猪 爱丽丝猪#00000001",
        "/佩戴成就 爱丽丝猪", "冒险，从一小步开始", "小小勇者", "光之剑", "像素存档框", "云端存档点",
        "/主题背景 经典", "/主题背景 舞台", "/主题背景 自动", "/取消佩戴成就",
    ):
        assert text in html
    assert card.mime_type == "image/gif" and card.byte_length < 7 << 20
    with Image.open(BytesIO(b64decode(card.image_base64))) as gif:
        assert gif.n_frames == (20 if first else 24)
        assert gif.info.get("loop") == (None if first else 0)
        gif.seek(1)
        assert gif.tile[0][1] == (40, 40, 472, 472)


@pytest.mark.asyncio
@pytest.mark.parametrize("first, lead", [
    (set(MIRRORS), "alice"), ({"storm", "mist"}, "storm"), ({"mist"}, "mist"), (set(), "clock"),
])
async def test_four_pigs_share_one_stage_and_keep_all_gifts(first, lead):
    cap = FakeRender()
    receipt = make_receipt(MIRRORS, first, name="platform-id")
    card = await PigCatcherRenderer(cap, _options()).render_admin_mirror_grant(receipt)
    assert len(cap.calls) == 1 and card.is_animated
    html = cap.calls[0][0]
    assert "未命名群友" in html and "platform-id" not in html
    assert html.count("data-stage=") == 1
    assert f'data-stage="{lead}"' in html and html.count("data-mirror=") == 4
    assert html.count("首次获得") == len(first) and html.count("再次获得") == 4 - len(first)
    assert (ALICE_DISH in html) is ("alice" in first)
    assert card.loop_count == (None if first else 0)
    for i, (key, spec) in enumerate(MIRRORS.items(), 1):
        assert f'alt="{spec.name}"' in html and f"<code>{i:08d}</code>" in html
        assert f"PG00AB{i:02d}" not in html
        if key in MIRROR_SETS:
            assert f"/佩戴成就 {spec.name}" in html
        else:
            assert f"/展示猪猪 {spec.name}" in html and f"/佩戴成就 {spec.name}" not in html
    assert "/主题背景 舞台" in html


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["storm", "mist"])
async def test_no_outfit_for_other_single_mirror_pigs(key):
    cap = FakeRender()
    receipt = make_receipt([key], [key])
    await PigCatcherRenderer(cap, _options()).render_admin_mirror_grant(receipt)
    html = cap.calls[0][0]
    assert f"/展示猪猪 {MIRRORS[key].name}#00000001" in html
    assert "/佩戴成就" not in html and "/主题背景" not in html and "解锁成就" not in html


@pytest.mark.asyncio
async def test_bad_or_unavailable_art_leaves_the_other_rows_readable(monkeypatch):
    cap = FakeRender()
    original = cards.mirror_art
    monkeypatch.setattr(cards, "mirror_art", lambda key: None if key.endswith("alice") else original(key))

    def absent(*args, **kwargs):
        raise OSError("missing")

    monkeypatch.setattr(cards, "cosmetic_detail", absent)
    card = await cards.render_admin_mirror_grant(PigCatcherRenderer(cap, _options()), make_receipt(MIRRORS, MIRRORS))
    html = cap.calls[0][0]
    assert card.mime_type == "image/png" and len(cap.calls) == 1
    assert html.count("立绘暂缺") == 1 and 'alt="雷晶猪"' in html
    assert "小小勇者" in html and "存档点苏打冻" in html and "/展示猪猪 爱丽丝猪#00000004" in html


@pytest.mark.asyncio
async def test_animation_budget_retains_static_card_and_full_recipient_name():
    cap = FakeRender()
    cap.result = {"image_base64": png_base64(width=1128, height=1532), "mime": "image/png"}
    name = "微光·" * 40
    card = await cards.render_admin_mirror_grant(
        PigCatcherRenderer(cap, _options(max_animation_bytes=1024)), make_receipt(MIRRORS, MIRRORS, name=name)
    )
    html = cap.calls[0][0]
    assert len(cap.calls) == 1 and not card.is_animated and card.mime_type == "image/png"
    assert name in html and html.count("data-mirror=") == 4 and "#FD00CD04" in html


@pytest.mark.asyncio
async def test_wrong_receipt_and_invalid_or_duplicate_results_do_not_render():
    cap = FakeRender()
    renderer = PigCatcherRenderer(cap, _options())
    receipt = make_receipt(MIRRORS, [])
    rows = json.loads(receipt.result_json)["grants"]
    invalid = [
        replace(receipt, result_type="admin-collectible-grant"),
        replace(receipt, result_json="{"),
        make_receipt(["clock"] * 4, []),
    ]
    for update in [
        {"mirror_key": "../unknown"}, {"first": 1}, {"edition_number": True}, {"edition_number": 0},
        {"dessert": {"name": ALICE_DISH, "short_code": "FD00CD04"}},
    ]:
        invalid.append(replace(receipt, result_json=json.dumps({"grants": [{**rows[0], **update}]})))
    for bad in invalid:
        with pytest.raises(RenderError):
            await cards.render_admin_mirror_grant(renderer, bad)
    assert not cap.calls
