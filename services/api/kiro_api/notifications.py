from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import asyncpg
from sqlalchemy.engine import make_url

from .config import get_settings

log = logging.getLogger("kiro.notifications")


class NotificationListener:
    def __init__(self, channel: str, receive: Callable, resync: Callable[[], None]) -> None:
        self.channel = channel
        self.receive = receive
        self.resync = resync
        self.connection: asyncpg.Connection | None = None
        self._task: asyncio.Task | None = None

    @property
    def healthy(self) -> bool:
        return (self._task is not None and not self._task.done()
                and self.connection is not None and not self.connection.is_closed())

    async def _connect(self) -> asyncpg.Connection:
        url = make_url(get_settings().database_url)
        options = url.translate_connect_args(username="user")
        options.update(url.query)
        options.pop("prepared_statement_cache_size", None)
        options.update(timeout=8, command_timeout=5, statement_cache_size=0)
        connection = await asyncpg.connect(**options)
        try:
            await connection.add_listener(self.channel, self.receive)
        except BaseException:
            connection.terminate()
            raise
        return connection

    async def start(self) -> None:
        if self._task is not None:
            return
        self.connection = await self._connect()
        self._task = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self.connection is not None:
            connection, self.connection = self.connection, None
            await connection.close(timeout=5)

    async def _watch(self) -> None:
        delay = 0.5
        while True:
            try:
                if self.connection is None:
                    self.connection = await self._connect()
                    self.resync()
                connection = self.connection
                disconnected = asyncio.Event()
                connection.add_termination_listener(lambda _, signal=disconnected: signal.set())
                while not connection.is_closed():
                    try:
                        await asyncio.wait_for(disconnected.wait(), timeout=20)
                        break
                    except TimeoutError:
                        await connection.execute("SELECT 1")
                        delay = 0.5
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
                log.warning("Notification channel %s unavailable: %s", self.channel, type(exc).__name__)
            if self.connection is not None:
                self.connection.terminate()
                self.connection = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 15)
