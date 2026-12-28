"""Offline Chromium acceptance of player cards. Run locally: python -m tools.verify_release_render --out <folder>."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

from pig_catcher.domain.battle_views import BattleView, FighterCard
from pig_catcher.domain.dispatch_views import DispatchLine, DispatchPanel, DispatchPigCard, DispatchView
from pig_catcher.domain.tour_views import TourView
from pig_catcher.rendering import models as m
from pig_catcher.rendering.animation import AnimatedCardComposer
from pig_catcher.rendering.food_rewards import FoodRewardItem, FoodRewardView
from pig_catcher.rendering.renderer import PigCatcherRenderer

ROOT = Path(m.__file__).resolve().parents[2]
LIBRARY = ROOT / "asset_library" / "current"
OPTIONS = m.RenderOptions(
    1200, 1600, 1, 15000, 12 << 20, 50 << 20, 100, '"Noto Sans CJK SC", "Microsoft YaHei", sans-serif'
)
NAME = "星野小麦"
NOW = "2026-12-14 19:23"
ROOM = "月光牧场"
DOM_CHECK = """root => {
 const r = root.getBoundingClientRect();
 const query = sel => Array.from(root.querySelectorAll(sel));
 const overflow = [root, ...query('*')].filter(e => e instanceof HTMLElement &&
   e.clientWidth > 0 && (e.scrollWidth > e.clientWidth+2 ||
     (e.scrollHeight > e.clientHeight+2 && getComputedStyle(e).overflowY === 'hidden')));
 const bounds = query('.pig-card__media, .asset-preview__media').map(e => {
  const b=e.getBoundingClientRect();return [b.x-r.x, b.y-r.y, b.width,b.height]
 });
 return {
  font:getComputedStyle(document.body).fontFamily, slots:bounds, width:r.width, height:r.height,
  missing:root.innerText.includes('暂缺')||root.innerText.includes('暂时不可用'),
  denied:root.innerText.includes('授权已撤回'), images:query('img').length,
  broken:query('img').filter(e=>!e.naturalWidth).length,
  overflow:[...new Set(overflow.map(e=>e.className||e.tagName))],
  escaped:query('script').length===0,
  thumbnail_code_px:query('.inventory-item__code strong')
    .map(e=>parseFloat(getComputedStyle(e).fontSize)*320/r.width)[0]
 }
}"""


class BrowserRenderer:
    def __init__(self, page):
        self.page = page
        self.facts = {}

    async def html2png(self, html, **kwargs):
        assert not kwargs["allow_network"]
        await self.page.set_content(html, wait_until="load")
        await self.page.evaluate("document.fonts.ready")
        root = self.page.locator(kwargs["selector"])
        self.facts = await root.evaluate(DOM_CHECK)
        data = await root.screenshot(type="png", timeout=30000)
        return {"image_base64": base64.b64encode(data).decode("ascii"), "mime": "image/png"}


def samples(entries):
    common = [e for e in entries if e["scope"] == "common"]
    sample_scope = min((e["group_scope_id"] for e in entries if e["group_scope_id"]), default=None)
    pig_total = sum(e["kind"] == "pig" and e["group_scope_id"] in (None, sample_scope) for e in entries)
    draw = next(e for e in common if e["display_name"] == "上流猪")
    source = LIBRARY / draw["image"]
    chef = next(e for e in common if e["kind"] == "food")
    dish = LIBRARY / chef["image"]
    animation = next(e for e in common if e["display_name"] == "像素猪")
    pig = m.PigCardViewModel(
        "抓猪成功",
        draw["display_name"],
        NAME,
        1,
        "普通",
        "P9J6W52B",
        draw["description"],
        56.4,
        0.67,
        80.32,
        0.7,
        0.25,
        "匀称",
        318,
        NOW,
        display_tags=tuple(draw["display_tags"]),
    )
    food = m.FoodCardViewModel(
        "做菜成功",
        chef["display_name"],
        NAME,
        1,
        "普通",
        "FD59WLM9",
        chef["description"],
        4.5,
        "适中",
        128,
        NOW,
        "上流猪#P9J6W52B",
        "获得少量经验",
        "contain",
        True,
        False,
        "PNG",
    )
    reward = dict(
        coin_reward=72,
        experience_reward=85,
        coin_balance=3654,
        player_level=18,
        level_title="牧场能手",
        level_progress_percent=75,
        total_experience=1275,
        next_level_experience=1700,
    )
    catch = replace(
        pig,
        **reward,
        daily_count=3,
        daily_limit=5,
        catalog_new=True,
        probability_line="1★ 40% · 2★ 30% · 3★ 17% · 4★ 8% · 5★ 4% · 6★ 1%",
        probability_sources="基础概率",
        item_name="幸运口哨",
        item_remaining_uses=2,
    )
    cook = replace(
        food,
        **reward,
        cookware_level=3,
        probability_line="5★ 90% · 6★ 10%",
        probability_sources="基础做菜概率",
        effect_summary="每次使用增加专属次数，剩余次数可在档案中查看。" * 4,
        effect_summaries=("本次未消耗额外道具",),
        excluded_summaries=("厨具和普通调料已保留",),
    )
    yield "catch", "static_pig_card", catch, source
    yield "detail", "static_pig_card", pig, source
    yield (
        "long_owner",
        "static_pig_card",
        replace(
            catch,
            owner_display_name="这是一位很喜欢抓猪的朋友" * 5,
            display_name="这是一个比较长的猪猪名称",
            description="今天的收获来自月光牧场。" * 22,
            probability_sources="群友" + "W" * 100,
            effect_summaries=("剩余两次",),
            excluded_summaries=("加成保留",),
        ),
        source,
    )
    yield "missing", "static_pig_card", replace(pig, is_animated=True), None
    yield "revoked", "static_pig_card", replace(pig, media_visible=False), source
    yield "cooking", "static_food_card", cook, dish
    yield "food_detail", "static_food_card", food, dish
    yield (
        "animated",
        "pig_card_base",
        replace(
            pig,
            display_name=animation["display_name"],
            is_animated=True,
            media_format="GIF",
            description=animation["description"],
            display_tags=(),
        ),
    )
    yield "animated_food", "food_card_base", replace(food, is_animated=True, media_format="GIF")
    yield "asset_preview", "asset_preview_base", m.AssetPreviewViewModel("像素猪", "移动中的像素", 1, "猪猪", "GIF", 8)
    tiles = []
    paths = {}
    for idx in range(12):
        rarity = idx % 6 + 1
        entry = (
            next(e for e in entries if e["kind"] == "pig" and e["rarity"] == rarity and e["scope"] == "common")
            if rarity < 6
            else draw
        )
        key = str(idx)
        paths[key] = LIBRARY / entry["image"]
        tiles.append(
            m.InventoryItemViewModel(
                key,
                entry["display_name"] if rarity < 6 else "群专属猪",
                f"AO78JP{idx:02}",
                rarity,
                156.4,
                123.98,
                "匀称",
                4567 - idx,
                idx != 5,
                True,
                "contain",
                is_favorite=idx in {0, 3, 7},
                activity_label="巡演中" if idx == 7 else "",
                display_tags=tuple(entry["display_tags"]),
            )
        )
    inventory = m.InventoryViewModel(NAME, 1, 4, 45, None, "价值降序", tuple(tiles))
    paths.pop("11")
    yield "inventory", "inventory", inventory, paths
    yield "empty", "inventory", replace(inventory, items=(), total_count=0, page_count=1), {}
    meal = m.FoodInventoryItemViewModel(
        "A", chef["display_name"], "F39AKL635", 1, 2.43, "适中", 153, True, False, "contain", True
    )
    yield (
        "food_inventory",
        "food_inventory",
        m.FoodInventoryViewModel(NAME, 1, 1, 2, None, "价值降序", (meal, replace(meal, key="B", is_animated=True))),
        {"A": dish},
    )
    yield (
        "batch",
        "batch_cook",
        m.BatchCookingViewModel(
            NAME,
            1,
            1,
            90,
            24,
            0,
            (),
            1,
            None,
            (m.BatchCookingItemViewModel("A", "蔬菜汤", "PL97JL26", 1, 3.4, "适中", 56, True, False, "contain"),),
        ),
        {"A": dish},
    )
    profile = m.ProfileViewModel(
        NAME,
        18,
        "牧场能手",
        1275,
        1700,
        75,
        3654,
        278,
        67,
        89,
        pig_total,
        4,
        3,
        5,
        18,
        3,
        "幸运口哨",
        2,
        3,
        51,
        4,
        25,
        80,
        collections=(m.CollectionProgressViewModel("Poppin’Party", "BanG Dream!", 3, 5, 5),),
        showcase_pig="上流猪#P9J6W52B",
        showcase_food="酸奶#WE754B43",
        level_catch_base_high_percent=13.0,
        level_catch_adjusted_high_percent=15.2,
        level_cooking_bonus_percent=7,
        next_refresh="12月15日 00:00",
        quota_notes=("糖醋排骨重置机会 1 次 · 发送 /重置额度 使用", "专属待用 · 个人美食 10 次 / 群美食 20 次"),
    )
    yield "profile", "profile", profile
    yield "profile_normal", "profile", replace(profile, quota_notes=())
    yield "profile_empty", "profile", replace(profile, quota_notes=(), next_refresh="", collections=())
    yield (
        "profile_long",
        "profile",
        replace(
            profile,
            coin_balance=12345678901,
            display_name="MoonWaves" * 8,
            armed_item_name="超级幸运口哨",
            showcase_pig="上流猪#KKKKKKKKKKKKKKKK",
            feast_status=("BUFF" + "M" * 110,),
            level=61,
            veteran_tier=5,
            veteran_claimed_tier=5,
            veteran_next_tier_level=None,
        ),
    )
    yield "framework", "framework_preview", m.FrameworkPreviewViewModel("开发验收", "6", 79, 4, 83)
    record = m.RecordItemViewModel("体长", 56.4, "cm", "上流猪", 1, "P9J6W52B", NAME, NOW)
    yield "records", "records", m.RecordsViewModel(ROOM, 1, 1, 1, (record,))
    giant = m.DailyGiantItemViewModel("A", 1, NAME, "上流猪", 1, "P9J6W52B", 56.4, 80.32, NOW, True, False, "contain")
    yield "daily_giants", "daily_giants", m.DailyGiantsViewModel(ROOM, NOW, 1, 8, (giant,), (giant,)), {"A": source}
    yield "item", "item_receipt", m.ItemReceiptViewModel("装备", "幸运口哨", "下次生效", 2, "提高稀有猪猪出现几率")
    trade = m.TradeListItemViewModel("R95KL637", "待确认", "上流猪", "P9J6W52B", 1, 200, NAME, "小麦", NOW)
    yield "trades", "trade_list", m.TradeListViewModel(NAME, 1, 1, 1, "全部", (trade,))
    yield (
        "economy",
        "economy_receipt",
        m.EconomyReceiptViewModel(
            "商城",
            "购买成功",
            "余额",
            "3654",
            "已购入",
            (m.EconomyReceiptRowViewModel("幸运口哨", "2 个"),),
            "请在背包中查看",
        ),
    )
    yield (
        "ledger",
        "ledger",
        m.LedgerViewModel(NAME, 1, 1, 1, 3654, 3654, (m.LedgerEntryViewModel("+72", True, 3654, "抓猪奖励", NOW),)),
    )
    product = m.StoreProductViewModel("幸运口哨", "消耗品", 150, "提升高星概率", 0, 0)
    yield "store", "store", m.StoreViewModel(NAME, 3654, 1, 1, 1, "全部", 3, 3, (product,))
    group = m.GroupEventViewModel(
        "rose",
        "全群事件",
        "糖醋排骨",
        "已取得资格",
        NAME,
        ROOM,
        NOW,
        "资格",
        "可用",
        (m.GroupEventRowViewModel("重置", "待使用", "等待主动重置"),),
        "请使用 /重置额度",
        "待使用",
        False,
    )
    yield "group_event", "group_event", group
    ranks = tuple(
        m.RankingItemViewModel(
            "A",
            i,
            NAME + str(i),
            f"{100 - i} 只",
            f"58/{pig_total}",
            "36/80",
            25,
            3654,
            "上流猪",
            "56.4 cm",
            1,
            "猪猪",
            True,
            False,
            "contain",
        )
        for i in range(1, 5)
    )
    yield "ranking", "ranking", m.RankingViewModel(ROOM, "抓猪", 1, 1, 4, ranks), {"A": source}
    yield (
        "ranking_missing",
        "ranking",
        m.RankingViewModel(
            ROOM,
            "抓猪",
            1,
            1,
            2,
            (replace(ranks[0], key="gone", is_animated=True), replace(ranks[1], key="private", media_visible=False)),
        ),
        {},
    )
    row = m.AchievementRowViewModel(
        "first", "首次抓猪", "收集", "铜", True, False, "抓到你的第一只猪猪", 1, 1, 10, "10 猪币", NOW
    )
    yield (
        "achieve",
        "achievement_overview",
        m.AchievementOverviewViewModel(NAME, 100, 8, 75, 10.67, "新手", "无", "无", "下一里程碑", "1 件", (row,)),
    )
    yield "achieve_page", "achievement_page", m.AchievementPageViewModel(NAME, "收集", 1, 1, 1, (row,))
    yield "unlock", "achievement_unlock", m.AchievementUnlockViewModel(NAME, 100, (row,))
    yield (
        "backfill",
        "achievement_backfill_summary",
        m.AchievementBackfillSummaryViewModel(NAME, 3, 30, "30 猪币", ("初次抓猪",)),
    )
    yield (
        "achieve_rank",
        "achievement_ranking",
        m.AchievementRankingViewModel(ROOM, 1, 1, 1, (m.AchievementRankingRowViewModel(1, NAME, 100, 8),)),
    )
    week = m.WeeklyCompetitionRowViewModel(1, NAME, "120", 36, "10", NOW)
    yield (
        "week",
        "weekly_competition",
        m.WeeklyCompetitionViewModel(
            1, "周冲榜", "进行中", ROOM, "抓猪", "本周", "剩 2 天", 1, 1, 1, "第 1 名", (week,)
        ),
    )
    yield (
        "award",
        "weekly_competition_award",
        m.WeeklyCompetitionAwardViewModel(1, "周冲榜", NAME, 1, "120", ("100 猪币",)),
    )
    send = dict(
        stats=(DispatchLine("等级", "Lv.3"),),
        panels=(DispatchPanel("奖励", (DispatchLine("猪币", "200"),)),),
        pigs=(DispatchPigCard("上流猪", "A", 1, draw["image"], ("宴会",), "正在旅行"),),
    )
    for kind in ("weekly-event", "red-packet", "cosmetics", "item-bag", "dispatch"):
        yield kind, "dispatch", DispatchView("牧场活动", NAME, presentation=kind, **send), {"A": source}
    yield "tour", "tour", TourView("乐队巡演", NAME, **send), {"A": source}
    fighter = FighterCard(NAME, "上流猪", "A", 3, "80kg", "50%", "2", "0", "低", "1", "0", "无", "无")
    yield (
        "battle",
        "battle",
        BattleView("猪猪对战", NAME, **send, fighters=(fighter, replace(fighter, player_name="星云"))),
        {"A": source},
    )
    yield (
        "rewards",
        "food_rewards",
        FoodRewardView(
            "享用美食",
            NAME,
            "糖醋排骨",
            "本次奖励",
            3654,
            36,
            (FoodRewardItem("A", "上流猪", "P9J6W52B", 1, image_relpath=draw["image"]),),
        ),
        {"A": source},
    )


def catalogs(entries, full):
    scopes = sorted({e["group_scope_id"] for e in entries if e["group_scope_id"]})
    for idx, scope in enumerate(scopes if full else scopes[:1]):
        for kind in ("pig", "food"):
            items, paths = [], {}
            for e in entries:
                if e["kind"] != kind or e["group_scope_id"] not in (scope, None):
                    continue
                key = e["template_id"]
                paths[key] = LIBRARY / e["image"]
                common = (key, e["display_name"], e["rarity"], True, 1)
                if kind == "pig":
                    collection = e["collection"] or {}
                    items.append(
                        m.CatalogItemViewModel(
                            *common,
                            56.4,
                            80.32,
                            collection.get("collection_name", ""),
                            collection.get("character_name", ""),
                            True,
                            True,
                            e["fit"],
                            tuple(e["display_tags"]),
                        )
                    )
                else:
                    items.append(m.FoodCatalogItemViewModel(*common, 2.5, True, True, e["fit"], "本次获得经验奖励"))
            name = "catalog" if kind == "pig" else "food_catalog"
            vm = m.CatalogViewModel if kind == "pig" else m.FoodCatalogViewModel
            if not full:
                items = items[:5] + [replace(items[-1], discovered=False)]
            if full and idx == 0:
                yield (
                    f"{name}_page",
                    name,
                    vm(
                        NAME,
                        len(items),
                        None,
                        False,
                        len(items),
                        len(items),
                        tuple(items[:12]),
                        page_label=f"第 1/{(len(items) + 11) // 12} 页 · 本页 12 项",
                    ),
                    paths,
                )
            yield (
                f"{name}_{idx}",
                name,
                vm(NAME, len(items), None, False, len(items) - int(not full), len(items), tuple(items)),
                paths,
            )


async def run(args):
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    entries = json.loads((LIBRARY / "assets.json").read_text(encoding="utf-8"))["entries"]
    results = {}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=args.channel, headless=True)
        for scale in (1, 2):
            page = await browser.new_page(
                viewport={"width": 1200, "height": 1600}, device_scale_factor=scale, offline=True
            )
            cap = BrowserRenderer(page)
            engine = PigCatcherRenderer(cap, replace(OPTIONS, device_scale_factor=scale))
            for key, method, *parameters in (*samples(entries), *catalogs(entries, args.full)):
                if scale == 2 and method not in {"pig_card_base", "food_card_base", "asset_preview_base"}:
                    continue
                if args.only and key not in args.only:
                    continue
                key = key if scale == 1 else f"{key}_2x"
                try:
                    data = await getattr(engine, "render_" + method)(*parameters)
                    flags = cap.facts
                    assert "Microsoft YaHei" in flags["font"], flags["font"]
                    assert not flags["overflow"], flags["overflow"]
                    if method in {"catalog", "food_catalog"} and args.full:
                        assert flags["images"] == len(parameters[0].items)
                    if isinstance(data, m.RenderedAssetPreviewBase):
                        slot = data.media_slot
                        flags["paste"] = [slot.x, slot.y, slot.width, slot.height]
                        assert flags["paste"] == [round(x * scale) for x in flags["slots"][0]]
                        assert not flags["missing"]
                        if key.startswith("animated") and not key.startswith("animated_food"):
                            gif = next(e for e in entries if e["display_name"] == "像素猪")
                            composed = await AnimatedCardComposer(max_output_bytes=50 << 20).compose(
                                base=data.image, source_path=LIBRARY / gif["image"], slot=slot
                            )
                            (out / f"{key}.gif").write_bytes(base64.b64decode(composed.image_base64))
                            with (
                                Image.open(out / f"{key}.gif") as preview,
                                Image.open(LIBRARY / gif["image"]) as source,
                            ):
                                assert preview.n_frames == source.n_frames
                                assert preview.info.get("loop") == source.info.get("loop")
                                for n in range(source.n_frames):
                                    source.seek(n)
                                    preview.seek(n)
                                    assert preview.info.get("duration") == (
                                        source.info.get("duration") or OPTIONS.missing_frame_duration_ms
                                    )
                            flags["gif_frames"] = composed.frame_count
                        data = data.image
                    flags["bytes"] = data.byte_length
                    raw = base64.b64decode(data.image_base64)
                    (out / f"{key}.png").write_bytes(raw)
                    with Image.open(BytesIO(raw)) as img:
                        img.thumbnail((320, 8000))
                        img.save(out / f"{key}-320.png")
                    results[key] = flags
                except Exception as err:
                    results[key] = {"error": repr(err)}
                print(key, results[key].get("error", results[key].get("overflow")), flush=True)
            await page.close()
        await browser.close()
    (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    if not results or any("error" in r or r["broken"] or not r["escaped"] for r in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--channel", default="chrome")
    parser.add_argument(
        "--full", action="store_true", help="Include private authorized assets in isolated local previews."
    )
    asyncio.run(run(parser.parse_args()))
