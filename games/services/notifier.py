"""Push a match version change to connected web browsers."""

import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


logger = logging.getLogger(__name__)


def match_group(match_pk: int) -> str:
    """Return the channel-layer group for one match."""
    return f'match_{match_pk}'


def game_changed(match_pk: int, version: int) -> None:
    """Announce a new match version; Redis failure leaves polling active."""
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        async_to_sync(layer.group_send)(
            match_group(match_pk),
            {'type': 'match.changed', 'version': version},
        )
    except Exception:
        logger.exception(
            'Could not push match %s version %s through the channel layer',
            match_pk,
            version,
        )
