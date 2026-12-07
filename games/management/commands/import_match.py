"""Import a match bundle as a read-only replay row."""

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Guild, Player
from games.services.bundle_io import read_bundle
from games.services.bundles import (BundleError, import_match, replay_guild,
                                    validate_bundle)
from games.services.errors import ServiceError


class Command(BaseCommand):
    """Import a bundle without touching Discord or the outbox."""

    help = 'Import a match bundle (.zip, .json.gz or .json) as a replay.'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('path', type=Path,
                            help='Input .zip, .json.gz or .json bundle.')
        parser.add_argument('--guild', type=int, default=None,
                            help='Discord server id of an existing guild.')
        parser.add_argument('--owner', default='',
                            help='Username of the local replay host.')
        parser.add_argument('--link-players', action='store_true',
                            help='Link seats to local players when possible.')
        parser.add_argument('--allow-version-mismatch', action='store_true',
                            help='Import even when the rules version differs.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Validate and report without writing.')

    def handle(self, *args: Any, **options: Any) -> None:
        path = Path(options['path'])
        if not path.exists():
            raise CommandError(f'{path} does not exist.')
        try:
            bundle = validate_bundle(read_bundle(path))
        except (OSError, BundleError) as error:
            raise CommandError(f'Invalid bundle: {error}') from error

        if options['dry_run']:
            self.stdout.write(self.style.SUCCESS(
                f'Valid bundle for {bundle["game"]["slug"]}: '
                f'{len(bundle["seats"])} seats, '
                f'{len(bundle["actions"])} actions.'))
            return

        guild = self._guild(options['guild'])
        owner = self._owner(options['owner'])
        try:
            match = import_match(
                bundle, guild=guild, owner=owner,
                link_players=bool(options['link_players']),
                allow_version_mismatch=bool(options['allow_version_mismatch']))
        except (BundleError, ServiceError) as error:
            raise CommandError(f'Import failed: {error}') from error
        self.stdout.write(self.style.SUCCESS(
            f'Imported match {match.pk} ({match.slug}) as a replay.'))

    @staticmethod
    def _guild(discord_id: int | None) -> Guild:
        if discord_id is None:
            return replay_guild()
        found = Guild.objects.filter(discord_id=discord_id).first()
        if found is None:
            raise CommandError(f'No guild with Discord id {discord_id}.')
        return found

    @staticmethod
    def _owner(username: str) -> Player | None:
        if not username:
            return None
        player = Player.objects.filter(username=username).first()
        if player is None:
            raise CommandError(f'No player named {username}.')
        return player
