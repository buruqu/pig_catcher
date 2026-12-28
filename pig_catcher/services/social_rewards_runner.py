"""Small durable-job poller, owned and awaited by the plugin lifecycle."""

import asyncio
from collections.abc import Awaitable, Callable
from logging import Logger

from .dispatch import DispatchResult
from .red_packets import RedPacketService
from .scheduled_rewards import ScheduledRewardService


class SocialRewardsRunner:
    def __init__(
        self,
        packets: RedPacketService,
        campaigns: ScheduledRewardService,
        *,
        logger: Logger,
        deliver: Callable[[str, DispatchResult], Awaitable[object]],
        interval: float = 15,
        birthday_tick: Callable[[], Awaitable[None]] | None = None,
        weekly_tick: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.packets = packets
        self.campaigns = campaigns
        self.logger = logger
        self.deliver = deliver
        self.interval = interval
        self.birthday_tick = birthday_tick
        self.weekly_tick = weekly_tick
        self._stop = asyncio.Event()
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        if self.task is None or self.task.done():
            self._stop.clear()
            self.task = asyncio.create_task(self._run(), name="pig-catcher-social-rewards")

    async def stop(self) -> None:
        self._stop.set()
        if self.task is not None:
            await self.task
            self.task = None

    async def tick(self) -> None:
        errors = []
        # 独立运营任务互不阻塞：一项故障仍需让其他已提交的公告得到发送机会。
        if self.birthday_tick is not None:
            try:
                await self.birthday_tick()
            except Exception as exc:
                self.logger.exception("抓猪乐队生日祭处理失败，已提交赠品将保留")
                errors.append(exc)
        if self.weekly_tick is not None:
            try:
                await self.weekly_tick()
            except Exception as exc:
                self.logger.exception("抓猪周榜交接失败；已提交奖励不会重复发放")
                errors.append(exc)
        try:
            await self.packets.expire()
        except Exception as exc:
            self.logger.exception("抓猪红包过期结算失败")
            errors.append(exc)
        try:
            await self.campaigns.ensure_mid_autumn_scheduled()
        except Exception as exc:
            self.logger.exception("抓猪活动登记失败")
            errors.append(exc)
        try:
            count = await self.campaigns.process_due()
            if count:
                self.logger.info("抓猪定时活动福利已入账：%s人", count)
        except Exception as exc:
            self.logger.exception("抓猪活动结算失败")
            errors.append(exc)
        # 只取仍待投递的已提交回执，沿用发送端的原子领取；失败时不重置领取状态。
        for stream, result in await self.campaigns.pending_notices():
            try:
                await self.deliver(stream, result)
            except Exception as exc:
                self.logger.exception("抓猪活动公告投递失败，继续处理其他群")
                errors.append(exc)
        if errors:
            raise errors[0]

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception:
                self.logger.exception("抓猪红包/活动定时处理失败；未提交事务将于下一轮安全重试")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval)
            except TimeoutError:
                pass
