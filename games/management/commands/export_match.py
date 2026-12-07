"""Write a full-information match bundle for another host."""

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from games.models import Match
from games.services.bundle_io import write_bundle
from games.services.bundles import export_match


class Command(BaseCommand):
    """Export a match, its log and every snapshot as one archive."""

    help = ('Export a complete match bundle. The suffix selects .zip '
            '(default), .json.gz/.gz or .json.')

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument('match_id', type=int, help='Match primary key.')
        parser.add_argument('path', type=Path, help='Output bundle file.')
        parser.add_argument('--overwrite', action='store_true',
                            help='Replace an existing file.')

    def handle(self, *args: Any, **options: Any) -> None:
        match = (Match.objects.select_related('guild', 'active_seat')
                 .filter(pk=options['match_id']).first())
        if match is None:
            raise CommandError(f'No match {options["match_id"]}.')
        path = Path(options['path'])
        if path.exists() and not options['overwrite']:
            raise CommandError(f'{path} already exists; pass --overwrite.')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_bundle(path, export_match(match))
        self.stdout.write(self.style.SUCCESS(
            f'Exported match {match.pk} to {path} '
            f'({path.stat().st_size} bytes).'))
