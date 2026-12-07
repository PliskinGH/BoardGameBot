"""Fork a historical position into a DEBUG-style local sandbox match."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Player
from games.models import Match
from games.services.errors import ServiceError
from games.services.forks import fork_match


class Command(BaseCommand):
    """Create a writable sandbox without Discord or outbox work."""

    help = 'Fork a match position into a local writable sandbox.'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('match_id', type=int, help='Source match pk.')
        parser.add_argument('position', type=int, help='Source position.')
        parser.add_argument('--owner', required=True,
                            help='Username of the sandbox superuser host.')
        parser.add_argument('--use-installed-rules', action='store_true',
                            help='Use installed rules when versions differ.')

    def handle(self, *args: Any, **options: Any) -> None:
        match = Match.objects.filter(pk=options['match_id']).first()
        if match is None:
            raise CommandError(f'No match {options["match_id"]}.')
        owner = Player.objects.filter(username=options['owner']).first()
        if owner is None:
            raise CommandError(f'No player named {options["owner"]}.')
        try:
            sandbox = fork_match(
                match, options['position'], owner,
                use_installed_rules=bool(options['use_installed_rules']))
        except ServiceError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(
            f'Created sandbox {sandbox.pk} from match {match.pk} '
            f'at position {options["position"]}.'))
