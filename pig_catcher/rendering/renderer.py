"""通过 MaiBot 公共 HTML 渲染能力生成经过校验的 PNG。"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
import os
import re
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Any, Protocol
from uuid import uuid4

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from markupsafe import Markup
from PIL import Image, UnidentifiedImageError

from ..domain.battle_views import BattleView
from ..domain.dispatch_views import DispatchView
from ..domain.display import format_length, format_measurement, format_weight
from ..domain.errors import RenderError
from ..domain.mirror_outfits import MIRROR_SETS
from ..domain.models import CommandReceipt
from ..domain.theme import THEME_LABELS, theme_mode
from ..domain.tour_views import TourView
from ..services.mirror_catch import mirror_art
from .admin_grants import admin_sp_grant_view
from .asset_icons import asset_icon
from .cosmetics import clear_cosmetic_cache, cosmetic_detail, weekly_event_art
from .feature_art import clear_feature_art_cache, feature_backdrop, feature_icon, feature_scene, feature_wheel
from .mirror_stage import mirror_animation
from .models import (
    AchievementBackfillSummaryViewModel,
    AchievementOverviewViewModel,
    AchievementPageViewModel,
    AchievementRankingViewModel,
    AchievementUnlockViewModel,
    AssetPreviewViewModel,
    BatchCookingViewModel,
    CatalogViewModel,
    DailyGiantsViewModel,
    EconomyReceiptViewModel,
    FoodCardViewModel,
    FoodCatalogViewModel,
    FoodInventoryViewModel,
    FrameworkPreviewViewModel,
    GroupEventViewModel,
    InventoryViewModel,
    ItemReceiptViewModel,
    LedgerViewModel,
    MediaSlot,
    PigCardViewModel,
    ProfileViewModel,
    RankingViewModel,
    RecordsViewModel,
    RenderedAssetPreviewBase,
    RenderedImage,
    RenderOptions,
    StoreViewModel,
    TradeListViewModel,
    WeeklyCompetitionAwardViewModel,
    WeeklyCompetitionViewModel,
)
from .sp_outfits import LONG_DESSERTS, outfit_cover, outfit_image
from .sp_stage import pig_poster, stage_animation, stage_asset, stage_slot

_LOGGER = logging.getLogger(__name__)
_CACHE_FILENAME = re.compile(r"[0-9a-f]{64}\.webp")
_ASSET_PREVIEW_SLOT = MediaSlot(x=38, y=154, width=500, height=500)
_PIG_CARD_SLOT = MediaSlot(x=38, y=164, width=480, height=480)
_FOOD_CARD_SLOT = MediaSlot(x=38, y=164, width=480, height=480)
_COMPACT_PREVIEW_MAX_SIDE = 256
_COMPACT_PREVIEW_WEBP_QUALITY = 82
_SINGLE_PREVIEW_WEBP_QUALITY = 90
_PREVIEW_CACHE_VERSION = "v1"
_MAX_HTML_RPC_BYTES = 12 * 1024 * 1024


class _PreviewUnavailable(RenderError):
    """单个素材不可读，可在原位显示缺图标识。"""


class HtmlRenderCapability(Protocol):
    """MaiBot `render.html2png` 能力的最小接口。"""

    async def html2png(self, html: str, **kwargs: object) -> object:
        """把完整 HTML 渲染为 PNG。"""


def _theme_poster(band: str) -> Path | None:
    if band.startswith("mirror-"):
        return mirror_art("pig-" + band)
    return stage_asset(band, "pig.png")


def _classic_background(template_name: str, view: object) -> bool:
    """每次渲染独立选择背景，避免并发出图时相互影响。"""
    mode = theme_mode(getattr(view, "theme_mode", "stage"))
    if mode != "auto":
        return mode == "classic"
    if template_name in {"profile.html", "cosmetic_receipt.html"}:
        return False
    if template_name in {"pig_card.html", "food_card.html"}:
        return not any(getattr(view, key, None) for key in ("sp_band", "mirror_series", "sp_bonus", "mirror_bonus"))
    return True


class PigCatcherRenderer:
    """封装本地模板、禁网渲染和 PNG 防御性校验。"""

    def __init__(
        self,
        capability: HtmlRenderCapability,
        options: RenderOptions,
        *,
        templates_root: Path | None = None,
        preview_cache_root: Path | None = None,
    ) -> None:
        self.capability = capability
        self.options = options
        # style 是原始文本节点。HTML 转义会把字体的引号变成 &#34;，使字体列表失效。
        family = options.font_family.strip()
        if not family or any(c in family for c in "{};<>\\\r\n") or "/*" in family:
            raise ValueError("字体列表包含不允许的 CSS 控制字符")
        self._css_font = Markup(family)
        root = templates_root or Path(__file__).with_name("templates")
        self.templates_root = Path(root).resolve()
        self._environment = Environment(
            loader=FileSystemLoader(self.templates_root),
            autoescape=select_autoescape(("html", "xml")),
            undefined=StrictUndefined,
            enable_async=False,
        )
        self._theme_css = (self.templates_root / "theme.css").read_text(encoding="utf-8")
        for stylesheet in (
            "cosmetic.css", "feature.css", "result_cards.css", "asset_icons.css", "concert.css", "sp_outfits.css",
        ):
            path = self.templates_root / stylesheet
            if path.is_file():
                self._theme_css += "\n" + path.read_text(encoding="utf-8")
        self._environment.globals.update(
            asset_icon=asset_icon,
            cosmetic_detail=cosmetic_detail,
            outfit_image=outfit_image,
            outfit_cover=outfit_cover,
            sp_long_desserts=LONG_DESSERTS,
            mirror_sets=MIRROR_SETS,
            weekly_event_art=weekly_event_art,
            feature_icon=feature_icon,
            feature_scene=feature_scene,
            feature_wheel=feature_wheel,
            feature_backdrop=feature_backdrop,
        )
        self._environment.filters.update(
            physical_weight=format_weight,
            physical_length=format_length,
            physical_measurement=format_measurement,
        )
        self.preview_cache_root = Path(preview_cache_root).resolve() if preview_cache_root is not None else None
        self._preview_cache: OrderedDict[tuple[object, ...], str] = OrderedDict()
        self._preview_cache_size = 0
        self._preview_cache_lock = asyncio.Lock()
        self._preview_key_locks: dict[tuple[object, ...], asyncio.Lock] = {}
        self._preprocess_semaphore = asyncio.Semaphore(max(1, int(self.options.media_preprocess_concurrency)))
        self._disk_cache_lock = Lock()

    async def render_framework_preview(
        self,
        view: FrameworkPreviewViewModel,
    ) -> RenderedImage:
        """渲染 2A 内部验收页；不会进入素材抽取池。"""

        template = self._environment.get_template("framework_preview.html")
        html = template.render(
            view=view,
            theme_css=self._theme_css,
            font_family=self._css_font,
        )
        try:
            result = await self.capability.html2png(
                html,
                selector="[data-pig-catcher-root]",
                viewport={
                    "width": self.options.card_width,
                    "height": self.options.viewport_height,
                },
                device_scale_factor=self.options.device_scale_factor,
                full_page=False,
                omit_background=False,
                wait_until="load",
                wait_for_selector="[data-render-ready='true']",
                wait_for_timeout_ms=0,
                render_timeout_ms=self.options.render_timeout_ms,
                allow_network=False,
            )
        except Exception as exc:
            raise RenderError(f"MaiBot HTML 图片渲染失败：{exc}") from exc
        return await asyncio.to_thread(self._normalize_result, result)

    async def render_asset_preview_base(
        self,
        view: AssetPreviewViewModel,
    ) -> RenderedAssetPreviewBase:
        """渲染没有烘焙素材的底图，供静态图或逐帧动画后处理复用。"""

        template = self._environment.get_template("asset_preview.html")
        html = template.render(
            view=view,
            theme_css=self._theme_css,
            font_family=self._css_font,
            media_data_url="",
        )
        image = await self._render_asset_html(html)
        return self._animation_base(image, _ASSET_PREVIEW_SLOT)

    async def render_static_asset_preview(
        self,
        view: AssetPreviewViewModel,
        source_path: Path,
    ) -> RenderedImage:
        """把单帧正式素材以内联 data URL 交给禁网 HTML 渲染。"""

        template = self._environment.get_template("asset_preview.html")
        media_data_url = await self._cached_preview_data_url(
            source_path,
            is_animated=False,
            max_side=self.options.single_media_preview_max_side,
            quality=_SINGLE_PREVIEW_WEBP_QUALITY,
        )
        html = template.render(
            view=view,
            theme_css=self._theme_css,
            font_family=self._css_font,
            media_data_url=media_data_url,
        )
        return await self._render_asset_html(html)

    async def render_pig_card_base(
        self,
        view: PigCardViewModel,
    ) -> RenderedAssetPreviewBase:
        """Render a single-pig card without baking animated source media."""

        image = await self._render_template(
            "pig_card.html",
            view=view,
            media_data_url="",
            composite_media=view.media_visible,
        )
        return self._animation_base(image, _PIG_CARD_SLOT)

    async def sp_image_preview(self, path: Path, *, band: str = "") -> str:
        # 调用方先按当前群核对可见性。普通角色卡只在独立舞台素材缺失时回退。
        poster = stage_asset(band, "pig.png")
        if poster:
            preview = await self._optional_preview(
                poster, is_animated=False, max_side=512, quality=_SINGLE_PREVIEW_WEBP_QUALITY
            )
            if preview:
                return preview
        return await self._optional_preview(
            path, is_animated=True, max_side=512, quality=_SINGLE_PREVIEW_WEBP_QUALITY
        )

    async def _stage_overlay(
        self, base: RenderedImage, band: str, filename: str, *, bonus: bool = False, slot: MediaSlot | None = None,
    ) -> RenderedImage:
        source = stage_asset(band, filename)
        if source is None:
            return base
        async with self._preprocess_semaphore:
            try:
                return await asyncio.to_thread(
                    stage_animation, base, source, bonus=bonus, max_bytes=self.options.max_animation_bytes,
                    missing_duration=self.options.missing_frame_duration_ms, slot=slot,
                )
            except (OSError, EOFError, ValueError, SyntaxError, OverflowError, Image.DecompressionBombError) as exc:
                _LOGGER.warning("SP 演出素材不可用，保留静态结算图（%s）", type(exc).__name__)
                return base

    async def render_admin_mirror_grant(self, receipt: CommandReceipt) -> RenderedImage:
        from .admin_mirror_card import render_admin_mirror_grant

        return await render_admin_mirror_grant(self, receipt)

    async def render_admin_sp_grant(self, receipt: CommandReceipt) -> RenderedImage:
        """整批合成一张送达回执，首获舞台只播一次。"""
        view = admin_sp_grant_view(receipt)
        lead = view.spotlight
        paths = {}
        for row in view.rows:
            band = row.spec.band
            if len(view.rows) > 1 and (poster := stage_asset(band, "pig.png")):
                paths[band] = poster
            if row.dessert_name and (dish := stage_asset(band, "dish.png")):
                paths[f"dish-{band}"] = dish
        previews = await self._list_media_data_urls(((key, True, False) for key in paths), paths)
        if len(view.rows) == 1 and (poster := stage_asset(lead.spec.band, "pig.png")):
            previews[lead.spec.band] = await self._optional_preview(
                poster, is_animated=False, max_side=512, quality=_SINGLE_PREVIEW_WEBP_QUALITY
            )
        base = await self._render_template("admin_sp_grant.html", view=view, previews=previews)
        if not previews.get(lead.spec.band):
            return base
        try:
            slot = self._animation_base(base, view.slot).media_slot
        except RenderError:
            # 非标准尺寸无法安全定位舞台，保留整张静态回执。
            return base
        return await self._stage_overlay(base, lead.spec.band, "debut.gif" if lead.first else "pig.gif", slot=slot)

    async def render_sp_pig_card(
        self, view: PigCardViewModel, source_path: Path | None
    ) -> RenderedImage:
        """同一条回执保留普通抓取结果，额外 SP 在独立舞台演出。"""
        bonus = view.sp_bonus
        poster = stage_asset(view.sp_band, "pig.png") if view.media_visible and not bonus else None
        media = ""
        if view.media_visible and (poster or source_path):
            media = await self._optional_preview(
                poster or source_path, is_animated=bool(view.is_animated and not poster),
                max_side=self.options.single_media_preview_max_side, quality=_SINGLE_PREVIEW_WEBP_QUALITY,
            )
        base = await self._render_template(
            "pig_card.html", view=replace(view, is_animated=False), media_data_url=media,
        )
        if bonus and bonus.get("image_data_url"):
            return await self._stage_overlay(
                base, str(bonus["band"]), "debut.gif" if bonus["first"] else "pig.gif", bonus=True,
            )
        if view.sp_band and view.media_visible and media:
            effect = "debut.gif" if view.mode_label == "猪猪展示" else "pig.gif"
            return await self._stage_overlay(base, view.sp_band, effect)
        return base

    async def render_mirror_win(self, view: PigCardViewModel, source_path: Path | None) -> RenderedImage:
        """同次安可保留原舞台演出和两份收获，单独命中时播放奇镜登场。"""
        bonus = dict(view.mirror_bonus or {})
        key = str(bonus["key"])
        poster = mirror_art("pig-mirror-" + key)
        bonus["image_data_url"] = await self._optional_preview(
            poster, is_animated=False, max_side=512, quality=_SINGLE_PREVIEW_WEBP_QUALITY,
        ) if poster else ""
        base = await self.render_sp_pig_card(replace(view, mirror_bonus=bonus), source_path)
        if view.sp_bonus or not bonus["image_data_url"]:
            return base
        return await self._mirror_overlay(base, "mirror:" + key, debut=True, bonus=True)

    async def render_mirror_pig_card(
        self, view: PigCardViewModel, source_path: Path | None, *, debut: bool,
    ) -> RenderedImage:
        """只在已授权的奇镜立绘上叠加镜面边框，失败沿用静态卡。"""
        base = await self.render_static_pig_card(view, source_path)
        if not (view.media_visible and view.mirror_series and source_path and source_path.is_file()):
            return base
        return await self._mirror_overlay(base, view.mirror_series, debut=debut)

    async def _mirror_overlay(
        self, base: RenderedImage, series: str, *, debut: bool, bonus: bool = False,
    ) -> RenderedImage:
        async with self._preprocess_semaphore:
            try:
                return await asyncio.to_thread(
                    mirror_animation, base, debut=debut, max_bytes=self.options.max_animation_bytes,
                    series=series, slot=stage_slot(base, bonus=bonus),
                )
            except (OSError, EOFError, ValueError, SyntaxError, OverflowError, Image.DecompressionBombError) as exc:
                _LOGGER.warning("奇镜演出不可用，保留静态卡（%s）", type(exc).__name__)
                return base

    async def render_mirror_dish(self, view: FoodCardViewModel, source_path: Path | None) -> RenderedImage:
        base = await self.render_static_food_card(view, source_path)
        if view.alice_dish and view.media_visible and source_path and source_path.is_file():
            return await self._mirror_overlay(base, "mirror:alice", debut=False)
        return base

    async def render_sp_food_card(self, view: FoodCardViewModel, source_path: Path | None) -> RenderedImage:
        poster = stage_asset(view.sp_band, "dish.png") if view.media_visible else None
        base = await self.render_static_food_card(replace(view, is_animated=False), poster or source_path)
        return await self._stage_overlay(base, view.sp_band, "dish.gif") if poster else base

    async def render_static_pig_card(
        self,
        view: PigCardViewModel,
        source_path: Path | None,
    ) -> RenderedImage:
        """Render one catch/detail card with static media or a privacy placeholder."""

        media_data_url = ""
        if view.media_visible:
            if source_path is not None and source_path.is_file():
                media_data_url = await self._optional_preview(
                    source_path,
                    is_animated=False,
                    max_side=self.options.single_media_preview_max_side,
                    quality=_SINGLE_PREVIEW_WEBP_QUALITY,
                )
        return await self._render_template(
            "pig_card.html",
            view=view,
            media_data_url=media_data_url,
        )

    async def render_profile(
        self, view: ProfileViewModel, media_paths: Mapping[str, Path] | None = None,
    ) -> RenderedImage:
        """展示位单独预览，动图仅取代表帧，坏图保留名字与编号。"""
        if media_paths is not None:
            previews = await self._list_media_data_urls(
                (("pig", bool(view.showcase_pig), True), ("food", bool(view.showcase_food), True)),
                media_paths,
            )
            view = replace(
                view, showcase_pig_image=previews.get("pig", ""), showcase_food_image=previews.get("food", ""),
            )
        return await self._render_template("profile.html", view=view)

    async def render_inventory(
        self,
        view: InventoryViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render one inventory page with deterministic animated-media previews."""

        media_data_urls = await self._list_media_data_urls(
            ((item.key, item.media_visible, item.is_animated) for item in view.items),
            media_paths,
        )
        return await self._render_template(
            "inventory.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_catalog(
        self,
        view: CatalogViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render one privacy-aware catalog page."""

        media_data_urls = await self._list_media_data_urls(
            (
                (
                    item.key,
                    item.media_visible and item.discovered,
                    item.is_animated,
                )
                for item in view.items
            ),
            media_paths,
        )
        return await self._render_template(
            "catalog.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_records(self, view: RecordsViewModel) -> RenderedImage:
        """Render current-group size and weight records."""

        return await self._render_template("records.html", view=view)

    async def render_daily_giants(
        self,
        view: DailyGiantsViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render today's current-group size and weight rankings."""

        items = (*view.size_items, *view.weight_items)
        media_data_urls = await self._list_media_data_urls(
            ((item.key, item.media_visible, item.is_animated) for item in items),
            media_paths,
        )
        return await self._render_template(
            "daily_giants.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_item_receipt(
        self,
        view: ItemReceiptViewModel,
    ) -> RenderedImage:
        """Render an item equip or cancellation receipt."""

        return await self._render_template("item_receipt.html", view=view)

    async def render_food_card_base(
        self,
        view: FoodCardViewModel,
    ) -> RenderedAssetPreviewBase:
        """Render a food card without baking animated source media."""

        image = await self._render_template(
            "food_card.html",
            view=view,
            media_data_url="",
            composite_media=view.media_visible,
        )
        return self._animation_base(image, _FOOD_CARD_SLOT)

    async def render_static_food_card(
        self,
        view: FoodCardViewModel,
        source_path: Path | None,
    ) -> RenderedImage:
        """Render one cooking/detail card with static media."""

        media_data_url = ""
        if view.media_visible:
            if source_path is not None and source_path.is_file():
                media_data_url = await self._optional_preview(
                    source_path,
                    is_animated=False,
                    max_side=self.options.single_media_preview_max_side,
                    quality=_SINGLE_PREVIEW_WEBP_QUALITY,
                )
        return await self._render_template(
            "food_card.html",
            view=view,
            media_data_url=media_data_url,
        )

    async def render_food_inventory(
        self,
        view: FoodInventoryViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render one food inventory page."""

        media_data_urls = await self._list_media_data_urls(
            ((item.key, item.media_visible, item.is_animated) for item in view.items),
            media_paths,
        )
        return await self._render_template(
            "food_inventory.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_food_catalog(
        self,
        view: FoodCatalogViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render one privacy-aware food catalog page."""

        media_data_urls = await self._list_media_data_urls(
            (
                (
                    item.key,
                    item.media_visible and item.discovered,
                    item.is_animated,
                )
                for item in view.items
            ),
            media_paths,
        )
        return await self._render_template(
            "food_catalog.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_batch_cook(
        self,
        view: BatchCookingViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render one batch-cooking grid with all produced foods."""

        media_data_urls = await self._list_media_data_urls(
            ((item.key, item.media_visible, item.is_animated) for item in view.items),
            media_paths,
        )
        return await self._render_template(
            "batch_cook.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_store(self, view: StoreViewModel) -> RenderedImage:
        """Render one store page."""

        return await self._render_template("store.html", view=view)

    async def render_economy_receipt(
        self,
        view: EconomyReceiptViewModel,
        *,
        showcase_path: Path | None = None,
    ) -> RenderedImage:
        """展示设置使用已复核的素材，动图也只取一帧。"""
        preview = ""
        if showcase_path is not None and view.showcase:
            preview = await self._optional_preview(
                showcase_path, is_animated=True, max_side=512, quality=_SINGLE_PREVIEW_WEBP_QUALITY,
            )
        return await self._render_template("economy_receipt.html", view=view, showcase_image=preview)

    async def render_group_event(
        self,
        view: GroupEventViewModel,
        source_path: Path | None = None,
        *,
        media_paths: Mapping[str, Path] | None = None,
    ) -> RenderedImage:
        """Render a high-impact group-wide announcement with bounded food media."""

        media_data_url = ""
        if view.media_visible and source_path is not None and source_path.is_file():
            media_data_url = await self._optional_preview(
                source_path,
                is_animated=view.is_animated,
                max_side=_COMPACT_PREVIEW_MAX_SIDE,
                quality=_COMPACT_PREVIEW_WEBP_QUALITY,
            )
        event_previews = await self._list_media_data_urls(
            ((item.key, item.media_visible, item.is_animated) for item in view.assets[:6]),
            media_paths or {},
        )
        return await self._render_template(
            "group_event.html",
            view=view,
            media_data_url=media_data_url,
            event_previews=event_previews,
        )

    async def render_ledger(self, view: LedgerViewModel) -> RenderedImage:
        """Render one reconciled pig-coin ledger page."""

        return await self._render_template("ledger.html", view=view)

    async def render_trade_list(
        self,
        view: TradeListViewModel,
    ) -> RenderedImage:
        """Render one current-player bilateral trade page."""

        return await self._render_template("trade_list.html", view=view)

    async def render_ranking(
        self,
        view: RankingViewModel,
        media_paths: Mapping[str, Path],
    ) -> RenderedImage:
        """Render one group leaderboard with static showcase media."""

        media_data_urls = await self._list_media_data_urls(
            ((item.key, item.media_visible, item.is_animated) for item in view.items),
            media_paths,
        )
        return await self._render_template(
            "leaderboard.html",
            view=view,
            media_data_urls=media_data_urls,
        )

    async def render_achievement_overview(self, view: AchievementOverviewViewModel) -> RenderedImage:
        return await self._render_template("achievement_overview.html", view=view)

    async def render_achievement_page(self, view: AchievementPageViewModel) -> RenderedImage:
        return await self._render_template("achievement_page.html", view=view)

    async def render_achievement_unlock(self, view: AchievementUnlockViewModel) -> RenderedImage:
        return await self._render_template("achievement_unlock.html", view=view)

    async def render_achievement_backfill_summary(self, view: AchievementBackfillSummaryViewModel) -> RenderedImage:
        return await self._render_template("achievement_backfill_summary.html", view=view)

    async def render_achievement_ranking(self, view: AchievementRankingViewModel) -> RenderedImage:
        return await self._render_template("achievement_ranking.html", view=view)

    async def render_weekly_competition(self, view: WeeklyCompetitionViewModel) -> RenderedImage:
        return await self._render_template("weekly_competition.html", view=view)

    async def render_weekly_competition_award(self, view: WeeklyCompetitionAwardViewModel) -> RenderedImage:
        return await self._render_template("weekly_competition_award.html", view=view)

    @staticmethod
    def _performance_posters(view: DispatchView | TourView, media_paths: Mapping[str, Path]) -> dict[str, Path]:
        paths = dict(media_paths)
        for pig in view.pigs:
            if pig.image_relpath and pig.short_code in paths and pig.rarity == 6:
                name = re.sub(r"^[1-5]\. ", "", pig.name)
                poster = pig_poster(name, pig.rarity, pig.template_id)
                if poster:
                    paths[pig.short_code] = poster
        return paths

    async def render_theme_preview(self, *, frame_id: str, mode: str) -> RenderedImage:
        """在两张样卡上对照同一套已登记外观，不授予或变更任何装扮。"""
        frame = cosmetic_detail(frame_id, kind="frame")
        example = not frame.get("stage_band")
        if example:
            frame = cosmetic_detail("frame-sp-mygo", kind="frame")
        band = frame["stage_band"]
        poster = None if outfit_cover(band) else _theme_poster(band)
        image = await self._optional_preview(
            poster, is_animated=False, max_side=440, quality=90,
        ) if poster else ""
        return await self._render_template(
            "theme_preview.html", frame=frame, mode=theme_mode(mode), labels=THEME_LABELS,
            example=example, poster=image,
            plate=cosmetic_detail(frame["id"].replace("frame-", "title-", 1), kind="title"),
        )

    async def render_dispatch(self, view: DispatchView, media_paths: Mapping[str, Path]) -> RenderedImage:
        # 派遣/奖励行李箱都是静态总览卡；遇到 GIF/APNG 猪图时取中间帧，
        # 不能让一只动态素材导致整张已结算回执降级成文字。
        previews = await self._list_media_data_urls(
            ((pig.short_code, bool(pig.image_relpath), True) for pig in view.pigs),
            self._performance_posters(view, media_paths),
        )
        if view.presentation == "cosmetics" and not _classic_background("cosmetic_receipt.html", view):
            band = cosmetic_detail(view.achievement_frame, kind="frame").get("stage_band", "")
            poster = _theme_poster(band) if band else None
            if band == "mirror-alice":
                previews["__stage_pig__"] = cosmetic_detail(view.achievement_frame, kind="frame")["image_data_url"]
            elif poster:
                previews["__stage_pig__"] = await self._optional_preview(
                    poster, is_animated=False, max_side=440, quality=90,
                )
        template = (
            "weekly_event.html"
            if view.presentation == "weekly-event"
            else "red_packet.html"
            if view.presentation in {"red-packet", "birthday"}
            else "cosmetic_receipt.html"
            if view.presentation == "cosmetics"
            else "item_bag.html"
            if view.presentation == "item-bag"
            or view.subtitle == "道具与奖励"
            or view.title == "成就奖励行李箱"
            else "dispatch.html"
        )
        return await self._render_template(template, view=view, previews=previews)

    def clear_art_cache(self) -> None:
        """Release bounded generated-art caches when the plugin is unloaded."""
        clear_cosmetic_cache()
        clear_feature_art_cache()

    async def render_food_rewards(self, view: Any, media_paths: Mapping[str, Path]) -> RenderedImage:
        """Receipt-backed rewards, with a bounded single-render 947 reveal."""
        from .food_rewards import reveal_receipt

        previews = await self._list_media_data_urls(
            ((item.key, bool(item.image_relpath) and item.media_visible, True) for item in view.items), media_paths,
        )
        artwork = ""
        if view.animation in {"pure-947", "original-947"}:
            art_path = Path(__file__).with_name("assets") / "947" / f"{view.animation}.png"
            if art_path.is_file():
                try:
                    artwork = await self._cached_preview_data_url(
                        art_path, is_animated=False, max_side=960, quality=90,
                    )
                except (RenderError, OSError, ValueError):
                    # Optional reveal art must never prevent delivery of the settled receipt.
                    artwork = ""
        result = await self._render_template("food_rewards.html", view=view, previews=previews, artwork=artwork)
        if artwork:
            async with self._preprocess_semaphore:
                try:
                    return await asyncio.to_thread(
                        reveal_receipt, result, max_bytes=self.options.max_animation_bytes, theme=view.animation,
                    )
                except (OSError, ValueError):
                    # A static receipt is preferable to losing the image over an optional flourish.
                    return result
        return result

    async def render_tour(self, view: TourView, media_paths: Mapping[str, Path]) -> RenderedImage:
        previews = await self._list_media_data_urls(
            ((pig.short_code, bool(pig.image_relpath), True) for pig in view.pigs),
            self._performance_posters(view, media_paths),
        )
        return await self._render_template("tour.html", view=view, previews=previews)

    async def render_battle(self, view: BattleView, media_paths: Mapping[str, Path]) -> RenderedImage:
        # 对战卡本身是静态结算图；战斗猪素材可能是伪装成 .jpg 的 GIF。
        # 统一允许取中间帧作为静态预览，静态图片仍只有一帧且行为不变。
        previews = await self._list_media_data_urls(
            ((pig.short_code, bool(pig.image_relpath), True) for pig in view.pigs),
            media_paths,
        )
        return await self._render_template("battle.html", view=view, previews=previews)

    async def _render_template(
        self,
        template_name: str,
        **context: object,
    ) -> RenderedImage:
        template = self._environment.get_template(template_name)
        html = template.render(
            **context,
            classic=_classic_background(template_name, context.get("view")),
            theme_css=self._theme_css,
            font_family=self._css_font,
        )
        return await self._render_asset_html(html)

    async def _list_media_data_urls(
        self,
        items: object,
        media_paths: Mapping[str, Path],
    ) -> dict[str, str]:
        requested: list[tuple[str, Path, bool]] = []
        for key, media_visible, is_animated in items:
            if not media_visible:
                continue
            path = media_paths.get(key)
            if path is None or not path.is_file():
                continue
            requested.append((str(key), Path(path), bool(is_animated)))
        if not requested:
            return {}
        previews = await asyncio.gather(
            *(
                self._optional_preview(
                    path,
                    is_animated=is_animated,
                    max_side=_COMPACT_PREVIEW_MAX_SIDE,
                    quality=_COMPACT_PREVIEW_WEBP_QUALITY,
                )
                for _, path, is_animated in requested
            )
        )
        return {key: preview for (key, _, _), preview in zip(requested, previews, strict=True) if preview}

    async def _optional_preview(self, path: Path, *, is_animated: bool, max_side: int, quality: int) -> str:
        """仅隔离坏图；不捕获取消、渲染失败或误将动图作静图的契约错误。"""
        try:
            return await self._cached_preview_data_url(
                path, is_animated=is_animated, max_side=max_side, quality=quality,
            )
        except (_PreviewUnavailable, OSError) as exc:
            _LOGGER.warning("抓猪预览素材不可用，保留其他内容并显示占位图（%s）", type(exc).__name__)
            return ""

    async def _cached_preview_data_url(
        self,
        source_path: Path,
        *,
        is_animated: bool,
        max_side: int,
        quality: int,
    ) -> str:
        path = Path(source_path).resolve()
        try:
            stat = path.stat()
        except OSError as exc:
            raise _PreviewUnavailable(f"预览素材不存在：{path.name}") from exc
        if not path.is_file():
            raise _PreviewUnavailable(f"预览素材不存在：{path.name}")
        key: tuple[object, ...] = (
            _PREVIEW_CACHE_VERSION,
            str(path),
            int(stat.st_size),
            int(stat.st_mtime_ns),
            bool(is_animated),
            int(max_side),
            int(quality),
        )
        async with self._preview_cache_lock:
            cached = self._preview_cache.get(key)
            if cached is not None:
                self._preview_cache.move_to_end(key)
                return cached
            key_lock = self._preview_key_locks.setdefault(key, asyncio.Lock())

        try:
            async with key_lock:
                async with self._preview_cache_lock:
                    cached = self._preview_cache.get(key)
                    if cached is not None:
                        self._preview_cache.move_to_end(key)
                        return cached
                async with self._preprocess_semaphore:
                    preview = await asyncio.to_thread(
                        self._load_or_build_preview_data_url,
                        key,
                        path,
                        is_animated,
                        int(max_side),
                        int(quality),
                    )
                await self._remember_preview(key, preview)
                return preview
        finally:
            # 单飞锁只服务一次 cache key 构建；素材换版/mtime 变化时不让旧锁
            # 在长时间运行的机器人进程中缓慢累积。
            async with self._preview_cache_lock:
                if self._preview_key_locks.get(key) is key_lock and not key_lock.locked():
                    self._preview_key_locks.pop(key, None)

    async def _remember_preview(self, key: tuple[object, ...], value: str) -> None:
        value_size = len(value)
        limit = max(1, int(self.options.media_preview_cache_bytes))
        async with self._preview_cache_lock:
            previous = self._preview_cache.pop(key, None)
            if previous is not None:
                self._preview_cache_size -= len(previous)
            if value_size <= limit:
                self._preview_cache[key] = value
                self._preview_cache_size += value_size
            while self._preview_cache and self._preview_cache_size > limit:
                _, stale_value = self._preview_cache.popitem(last=False)
                self._preview_cache_size -= len(stale_value)

    def _load_or_build_preview_data_url(
        self,
        key: tuple[object, ...],
        source_path: Path,
        is_animated: bool,
        max_side: int,
        quality: int,
    ) -> str:
        payload: bytes | None = None
        cache_path: Path | None = None
        if self.preview_cache_root is not None:
            digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()
            cache_path = self.preview_cache_root / f"{digest}.webp"
            with self._disk_cache_lock:
                if cache_path.is_file() and not cache_path.is_symlink():
                    try:
                        candidate = cache_path.read_bytes()
                        self._validate_preview_payload(candidate, max_side=max_side)
                        payload = candidate
                        os.utime(cache_path, None)
                    except (OSError, RenderError):
                        # 不依赖删除权限。坏缓存由下方成功构建的衍生图原子替换。
                        pass
        if payload is None:
            payload = self._preview_bytes_sync(
                source_path, is_animated=is_animated, max_side=max_side, quality=quality,
            )
            if cache_path is not None:
                try:
                    with self._disk_cache_lock:
                        cache_path.parent.mkdir(parents=True, exist_ok=True)
                        temporary = cache_path.with_name(f".{cache_path.name}.{uuid4().hex}.tmp")
                        try:
                            temporary.write_bytes(payload)
                            os.replace(temporary, cache_path)
                        finally:
                            temporary.unlink(missing_ok=True)
                        self._prune_disk_preview_cache()
                except OSError as exc:
                    _LOGGER.warning("抓猪预览缓存暂不可写，继续使用内存预览（%s）", type(exc).__name__)
        return f"data:image/webp;base64,{base64.b64encode(payload).decode('ascii')}"

    def _prune_disk_preview_cache(self) -> None:
        root = self.preview_cache_root
        if root is None or not root.is_dir():
            return
        limit = max(1, int(self.options.media_preview_disk_cache_bytes))
        # 只统计本渲染器的摘要文件，复用目录项元数据，未超预算时无须排序。
        total = 0
        files: list[tuple[int, str, int]] = []
        with os.scandir(root) as entries:
            for entry in entries:
                if not _CACHE_FILENAME.fullmatch(entry.name) or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                total += stat.st_size
                files.append((stat.st_mtime_ns, entry.name, stat.st_size))
        if total > limit:
            for _, name, size in sorted(files):
                (root / name).unlink(missing_ok=True)
                total -= size
                if total <= limit:
                    break

    @staticmethod
    def _preview_bytes_sync(
        source_path: Path,
        *,
        is_animated: bool,
        max_side: int,
        quality: int,
    ) -> bytes:
        path = Path(source_path)
        if not path.is_file():
            raise _PreviewUnavailable(f"预览素材不存在：{path.name}")
        try:
            with Image.open(path) as source:
                frame_count = int(getattr(source, "n_frames", 1))
                if is_animated:
                    source.seek(max(0, frame_count // 2))
                elif frame_count > 1:
                    raise RenderError("动画素材必须使用逐帧合成，不能截成静态图片")
                frame = source.convert("RGBA")
                frame.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                output = BytesIO()
                frame.save(output, format="WEBP", quality=quality, method=4)
                return output.getvalue()
        except RenderError:
            raise
        except (OSError, EOFError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise _PreviewUnavailable(f"预览素材无法解码：{path.name}") from exc

    @staticmethod
    def _validate_preview_payload(payload: bytes, *, max_side: int) -> None:
        try:
            with Image.open(BytesIO(payload)) as image:
                if image.format != "WEBP" or int(getattr(image, "n_frames", 1)) != 1:
                    raise RenderError("预览缓存格式无效")
                if max(image.size) > max_side:
                    raise RenderError("预览缓存尺寸超过上限")
                image.verify()
        except RenderError:
            raise
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise RenderError("预览缓存无法解码") from exc

    @staticmethod
    def _compact_preview_data_url(
        source_path: Path,
        *,
        is_animated: bool,
    ) -> str:
        """为紧凑列表生成有界静态预览，避免原图 Base64 撑破 RPC 帧。"""

        payload = PigCatcherRenderer._preview_bytes_sync(
            source_path,
            is_animated=is_animated,
            max_side=_COMPACT_PREVIEW_MAX_SIDE,
            quality=_COMPACT_PREVIEW_WEBP_QUALITY,
        )
        return f"data:image/webp;base64,{base64.b64encode(payload).decode('ascii')}"

    @staticmethod
    def _animated_preview_data_url(source_path: Path) -> str:
        """兼容旧调用：提取确定性的中间帧紧凑预览。"""

        return PigCatcherRenderer._compact_preview_data_url(
            source_path,
            is_animated=True,
        )

    def _animation_base(self, image: RenderedImage, slot: MediaSlot) -> RenderedAssetPreviewBase:
        # 媒体槽按 CSS 像素定义。宿主可输出 CSS 尺寸，或按设备像素倍率截图。
        scale = self.options.device_scale_factor
        if scale != 1 and abs(image.width - 1128 * scale) <= 1:
            slot = MediaSlot(
                x=round(slot.x * scale),
                y=round(slot.y * scale),
                width=round(slot.width * scale),
                height=round(slot.height * scale),
                fit=slot.fit,
            )
        self._validate_slot(slot, image)
        return RenderedAssetPreviewBase(image=image, media_slot=slot)

    @staticmethod
    def _validate_slot(slot: MediaSlot, image: RenderedImage) -> None:
        if slot.x + slot.width > image.width or slot.y + slot.height > image.height:
            raise RenderError("图片底图尺寸不足以容纳固定素材区域")

    async def _render_asset_html(self, html: str) -> RenderedImage:
        html_size = len(html.encode("utf-8"))
        if html_size > _MAX_HTML_RPC_BYTES:
            raise RenderError(f"HTML 渲染请求为 {html_size} 字节，超过插件的 {_MAX_HTML_RPC_BYTES} 字节 RPC 安全上限")
        try:
            result = await self.capability.html2png(
                html,
                selector="[data-pig-catcher-root]",
                viewport={
                    "width": self.options.card_width,
                    "height": self.options.viewport_height,
                },
                device_scale_factor=self.options.device_scale_factor,
                full_page=False,
                omit_background=False,
                wait_until="load",
                wait_for_selector="[data-render-ready='true']",
                wait_for_timeout_ms=0,
                render_timeout_ms=self.options.render_timeout_ms,
                allow_network=False,
            )
        except Exception as exc:
            raise RenderError(f"MaiBot 素材图片渲染失败：{exc}") from exc
        return await asyncio.to_thread(self._normalize_result, result)

    def _normalize_result(self, result: object) -> RenderedImage:
        image_base64 = self._result_value(result, "image_base64", "base64")
        if not isinstance(image_base64, str) or not image_base64.strip():
            raise RenderError("MaiBot 渲染结果缺少 image_base64")
        encoded = image_base64.strip()
        if encoded.startswith("data:"):
            header, separator, payload = encoded.partition(",")
            if not separator or ";base64" not in header.lower():
                raise RenderError("MaiBot 渲染结果包含不支持的 data URL")
            encoded = payload
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise RenderError("MaiBot 渲染结果不是有效 Base64") from exc
        if not raw:
            raise RenderError("MaiBot 渲染结果是空图片")
        if len(raw) > self.options.max_png_bytes:
            raise RenderError(f"渲染图片大小 {len(raw)} 字节超过上限 {self.options.max_png_bytes} 字节")

        mime_type = self._result_value(result, "mime", "mime_type")
        if mime_type is not None and str(mime_type).lower() != "image/png":
            raise RenderError(f"渲染结果格式必须是 image/png，实际为 {mime_type}")
        width, height = self._inspect_png(raw)
        reported_width = self._optional_positive_int(self._result_value(result, "width"))
        reported_height = self._optional_positive_int(self._result_value(result, "height"))
        if reported_width is not None and abs(reported_width - width) > 1:
            raise RenderError(f"渲染结果宽度元数据 {reported_width} 与 PNG {width} 不一致")
        if reported_height is not None and abs(reported_height - height) > 1:
            raise RenderError(f"渲染结果高度元数据 {reported_height} 与 PNG {height} 不一致")
        return RenderedImage(
            image_base64=encoded,
            mime_type="image/png",
            width=width,
            height=height,
            byte_length=len(raw),
        )

    @staticmethod
    def _result_value(result: object, *names: str) -> Any:
        if isinstance(result, Mapping):
            for name in names:
                if name in result:
                    return result[name]
            return None
        for name in names:
            if hasattr(result, name):
                return getattr(result, name)
        return None

    @staticmethod
    def _optional_positive_int(value: object) -> int | None:
        if value is None:
            return None
        try:
            normalized = int(value)
        except (TypeError, ValueError) as exc:
            raise RenderError("渲染结果包含无效尺寸元数据") from exc
        if normalized <= 0:
            raise RenderError("渲染结果包含非正尺寸元数据")
        return normalized

    @staticmethod
    def _inspect_png(raw: bytes) -> tuple[int, int]:
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format != "PNG":
                    raise RenderError(f"渲染结果并非 PNG，而是 {image.format or '未知格式'}")
                image.load()
                width, height = image.size
                rgba = image.convert("RGBA")
                alpha = rgba.getchannel("A")
                if alpha.getbbox() is None:
                    raise RenderError("渲染结果完全透明")
                if all(low == high for low, high in rgba.getextrema()):
                    raise RenderError("渲染结果是没有可见内容的纯色图片")
        except RenderError:
            raise
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise RenderError("渲染结果无法作为安全 PNG 解码") from exc
        if width <= 0 or height <= 0:
            raise RenderError("渲染结果尺寸无效")
        return width, height
