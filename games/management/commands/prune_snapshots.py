"""Delete action snapshots for finished matches past their retention window."""

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from games.models import ActionSnapshot, Match, MatchStatus

DEFAULT_KEEP = 0
DEFAULT_FINISHED_BEFORE_DAYS = 7


class Command(BaseCommand):
    """Keep active matches intact and expire old finished history."""

    help = ('Delete old action snapshots. By default only finished matches '
            'older than seven days are touched, and all their snapshots go.')

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('--keep', type=int, default=DEFAULT_KEEP,
                            help='Snapshots to keep per eligible match '
                                 f'(default {DEFAULT_KEEP}).')
        parser.add_argument('--finished-before', type=int,
                            default=DEFAULT_FINISHED_BEFORE_DAYS,
                            help='Only finished matches finished more than '
                                 'this many days ago (default '
                                 f'{DEFAULT_FINISHED_BEFORE_DAYS}).')
        parser.add_argument('--include-active', action='store_true',
                            help='Also prune active matches to --keep.')
        parser.add_argument('--dry-run', action='store_true',
                            help='Report what would be deleted.')

    def handle(self, *args: Any, **options: Any) -> None:
        keep = int(options['keep'])
        if keep < 0:
            raise CommandError('--keep must be zero or more.')
        days = int(options['finished_before'])
        if days < 0:
            raise CommandError('--finished-before must be zero or more.')
        dry_run = bool(options['dry_run'])
        verb = 'would delete' if dry_run else 'deleted'
        cutoff = timezone.now() - timedelta(days=days)

        eligible = Match.objects.filter(actions__isnull=False).distinct()
        finished = eligible.filter(
            status=MatchStatus.FINISHED,
            finished_at__isnull=False,
            finished_at__lt=cutoff)
        if options['include_active']:
            eligible = finished | eligible.filter(status=MatchStatus.ACTIVE)
        else:
            eligible = finished
        total = 0
        for match in eligible.order_by('pk').iterator():
            stale = list(ActionSnapshot.objects.filter(action__match=match)
                         .order_by('-action__seq')
                         .values_list('pk', flat=True)[keep:])
            if not stale:
                continue
            total += len(stale)
            if not dry_run:
                ActionSnapshot.objects.filter(pk__in=stale).delete()
            self.stdout.write(f'Match {match.pk}: kept {keep}, '
                              f'{verb} {len(stale)}.')
        self.stdout.write(self.style.SUCCESS(
            f'{verb.capitalize()} {total} snapshots.'))
