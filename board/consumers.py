"""WebSocket updates for read-only match displays."""

import asyncio
import logging
from contextlib import suppress
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from games.models import Match

from games.services import notifier


logger = logging.getLogger(__name__)

GROUP_REFRESH_SECONDS = 30
GROUP_REFRESH_TIMEOUT = 10


def _can_connect(match_pk: int, user: Any) -> bool:
    """Check public visibility or authentication without exposing match data."""
    match = (
        Match.objects.select_related('guild')
        .filter(pk=match_pk)
        .first()
    )
    if match is None:
        return False
    if match.is_replay:
        return False
    if match.is_sandbox:
        return bool(getattr(user, 'is_superuser', False))
    return bool(user.is_authenticated or match.guild.public_display)


_can_connect_async = database_sync_to_async(_can_connect)


class MatchConsumer(AsyncJsonWebsocketConsumer):
    """Join one match group and receive only match version notifications."""

    group_name = ''
    _heartbeat: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        pk = int(self.scope['url_route']['kwargs']['pk'])
        if not await _can_connect_async(pk, self.scope['user']):
            await self.close(code=4404)
            return

        self.group_name = notifier.match_group(pk)
        try:
            await self._refresh_group()
        except Exception:
            logger.exception('Could not join the group for match %s', pk)
            await self.close()
            return
        await self.accept()
        self._heartbeat = asyncio.create_task(self._keep_group())

    async def disconnect(self, code: int) -> None:
        heartbeat = self._heartbeat
        self._heartbeat = None
        if heartbeat is not None and heartbeat is not asyncio.current_task():
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        if self.group_name:
            try:
                await asyncio.wait_for(
                    self.channel_layer.group_discard(
                        self.group_name,
                        self.channel_name,
                    ),
                    timeout=GROUP_REFRESH_TIMEOUT,
                )
            except Exception:
                logger.exception(
                    'Could not leave the group for match %s',
                    self.group_name,
                )

    async def _refresh_group(self) -> None:
        """Re-add this connection so a restarted Redis keeps the group."""
        await asyncio.wait_for(
            self.channel_layer.group_add(self.group_name, self.channel_name),
            timeout=GROUP_REFRESH_TIMEOUT,
        )

    async def _keep_group(self) -> None:
        """Detect a dead Redis and close the socket so the page can poll."""
        try:
            while True:
                await asyncio.sleep(GROUP_REFRESH_SECONDS)
                await self._refresh_group()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                'Could not refresh the group for match %s',
                self.group_name,
            )
            await self.close()

    async def match_changed(self, event: dict[str, Any]) -> None:
        await self.send_json({
            'type': 'match.changed',
            'version': event['version'],
        })
