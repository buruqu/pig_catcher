"""渲染和图片发送失败时的纯文字降级。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from time import perf_counter
from typing import Protocol

from .models import RenderedImage


class SendCapability(Protocol):
    """MaiBot `send` 能力的最小接口。"""

    async def image(self, image_base64: str, stream_id: str) -> object:
        """发送 Base64 图片。"""

    async def hybrid(self, segments: list[dict[str, str]], stream_id: str) -> object:
        """Send a card and its copyable commands in the same message."""

    async def text(self, text: str, stream_id: str) -> object:
        """发送纯文字。"""


class RenderDelivery:
    """把图片渲染与发送故障隔离在业务事务之外。"""

    def __init__(
        self,
        send: SendCapability,
        *,
        logger: logging.Logger,
        fallback_to_text: bool,
        max_concurrent_deliveries: int = 3,
        max_concurrent_image_sends: int = 4,
        queue_timeout_ms: int = 8000,
        image_send_queue_timeout_ms: int = 12000,
        render_timeout_ms: int = 15000,
        image_send_timeout_ms: int = 20000,
        text_send_timeout_ms: int = 5000,
    ) -> None:
        self.send = send
        self.logger = logger
        self.fallback_to_text = fallback_to_text
        self.max_concurrent_deliveries = max(1, int(max_concurrent_deliveries))
        self.max_concurrent_image_sends = max(
            1,
            int(max_concurrent_image_sends),
        )
        self.queue_timeout_seconds = max(0.1, int(queue_timeout_ms) / 1000)
        self.image_send_queue_timeout_seconds = max(
            0.1,
            int(image_send_queue_timeout_ms) / 1000,
        )
        self.render_timeout_seconds = max(0.1, int(render_timeout_ms) / 1000)
        self.image_send_timeout_seconds = max(0.1, int(image_send_timeout_ms) / 1000)
        self.text_send_timeout_seconds = max(0.1, int(text_send_timeout_ms) / 1000)
        self._render_slots = asyncio.Semaphore(self.max_concurrent_deliveries)
        self._image_send_slots = asyncio.Semaphore(
            self.max_concurrent_image_sends
        )

        # 同时投递多条回执时，失败原因只属于当前任务。
        self._failure: ContextVar[str] = ContextVar("pig_delivery_failure", default="")

    @property
    def failure_reason(self) -> str:
        return self._failure.get() or "回执未送达"

    async def send_image_or_text(
        self,
        *,
        stream_id: str,
        render: Callable[[], Awaitable[RenderedImage]],
        fallback_text: str,
        rendering_enabled: bool = True,
        image_note: str = "",
    ) -> bool:
        """成功发送任一表现形式时返回 True，否则返回 False。"""

        self._failure.set("")
        if not rendering_enabled:
            self._failure.set("图片渲染已关闭")
            return await self._send_fallback(stream_id, fallback_text)
        queued_at = perf_counter()
        try:
            await asyncio.wait_for(
                self._render_slots.acquire(),
                timeout=self.queue_timeout_seconds,
            )
        except TimeoutError:
            self._failure.set("渲染排队超时")
            self.logger.warning(
                "抓猪图片队列繁忙，等待 %.0f ms 后改用纯文字降级",
                (perf_counter() - queued_at) * 1000,
            )
            return await self._send_fallback(stream_id, fallback_text)
        queue_ms = (perf_counter() - queued_at) * 1000
        rendered: RenderedImage | None = None
        sent = False
        image_send_timed_out = False
        render_ms = 0.0
        send_ms = 0.0
        try:
            render_started = perf_counter()
            try:
                rendered = await asyncio.wait_for(
                    render(),
                    timeout=self.render_timeout_seconds,
                )
            except TimeoutError:
                self._failure.set("图片生成超时")
                self.logger.warning(
                    "抓猪图片生成超时（%.0f ms），准备使用纯文字降级",
                    self.render_timeout_seconds * 1000,
                )
            except Exception:
                self._failure.set("图片生成失败")
                self.logger.exception("抓猪图片生成失败，准备使用纯文字降级")
            render_ms = (perf_counter() - render_started) * 1000
        finally:
            self._render_slots.release()
        send_queue_ms = 0.0
        if rendered is not None:
            send_queued_at = perf_counter()
            try:
                await asyncio.wait_for(
                    self._image_send_slots.acquire(),
                    timeout=self.image_send_queue_timeout_seconds,
                )
            except TimeoutError:
                self._failure.set("图片发送排队超时")
                self.logger.warning(
                    "抓猪图片已生成，但发送队列繁忙（等待 %.0f ms），准备使用纯文字降级",
                    (perf_counter() - send_queued_at) * 1000,
                )
            else:
                send_queue_ms = (perf_counter() - send_queued_at) * 1000
                send_started = perf_counter()
                try:
                    if image_note:
                        request = self.send.hybrid([
                            {"type": "image", "binary_data_base64": rendered.image_base64},
                            {"type": "text", "content": "\n" + image_note},
                        ], stream_id)
                    else:
                        request = self.send.image(rendered.image_base64, stream_id)
                    sent = bool(await asyncio.wait_for(request, timeout=self.image_send_timeout_seconds))
                except TimeoutError:
                    image_send_timed_out = True
                    self._failure.set("图片发送超时，结果未知，未补发文字")
                    self.logger.warning(
                        "抓猪图片发送等待超时（%.0f ms）；发送结果不确定，"
                        "为避免重复公示，本次不再补发文字",
                        self.image_send_timeout_seconds * 1000,
                    )
                except Exception:
                    self.logger.exception("抓猪图片发送失败，准备使用纯文字降级")
                finally:
                    send_ms = (perf_counter() - send_started) * 1000
                    self._image_send_slots.release()
        if sent:
            assert rendered is not None
            self.logger.info(
                "抓猪图片交付完成：渲染排队=%.0fms，渲染=%.0fms，发送排队=%.0fms，发送=%.0fms，图片=%s字节",
                queue_ms,
                render_ms,
                send_queue_ms,
                send_ms,
                rendered.byte_length,
            )
            return True
        if image_send_timed_out:
            return False
        if rendered is not None and send_ms > 0:
            self._failure.set("图片发送失败")
            self.logger.warning(
                "抓猪图片发送接口返回失败，准备使用纯文字降级：渲染排队=%.0fms，渲染=%.0fms，发送排队=%.0fms，发送=%.0fms",
                queue_ms,
                render_ms,
                send_queue_ms,
                send_ms,
            )
        return await self._send_fallback(stream_id, fallback_text)

    async def _send_fallback(self, stream_id: str, fallback_text: str) -> bool:
        reason = self._failure.get() or "图片未送达"
        if not self.fallback_to_text:
            self._failure.set(f"{reason}，文字回退已关闭")
            return False
        try:
            sent = bool(
                await asyncio.wait_for(
                    self.send.text(fallback_text, stream_id),
                    timeout=self.text_send_timeout_seconds,
                )
            )
            self._failure.set("" if sent else f"{reason}，文字发送失败")
            return sent
        except TimeoutError:
            self._failure.set(f"{reason}，文字发送超时，结果未知")
            self.logger.warning(
                "抓猪纯文字降级发送超时（%.0f ms）",
                self.text_send_timeout_seconds * 1000,
            )
            return False
        except Exception:
            self._failure.set(f"{reason}，文字发送异常")
            self.logger.exception("抓猪纯文字降级发送失败")
            return False
