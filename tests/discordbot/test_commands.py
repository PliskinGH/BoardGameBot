"""Tests for the /match commands."""

import asyncio
from unittest import mock

from django.test import TransactionTestCase, override_settings

from core.services import permissions
from core.models import Guild
from discordbot.choices import match_label, open_matches
from discordbot.cogs.manager import ManagerCog
from discordbot.cogs.match import MatchCog, game_autocomplete, match_autocomplete
from bgb_engine.examples.card_sample.definition import CardSampleGame
from games.models import GuildGame, Match, MatchStatus, UndoPolicy
from games.services import matches, undo
from tests.discordbot.fakes import (FakeChannel, FakeGuild, FakeInteraction,
                                    FakeRole, FakeThread, FakeUser,
                                    bot_match, discord_player, interaction_for,
                                    mark_hand, setup_match)
from tests.factories import play_first
from tests.support import NoDiscordMixin


def run(command, interaction, *args, cog_class=MatchCog, **kwargs):
    """Run one slash command the way Discord would."""
    cog = cog_class(mock.Mock())
    asyncio.run(command.callback(cog, interaction, *args, **kwargs))


def enable_game(discord_id: int = 7, slug: str = 'card-sample-game'):
    """Make a game available in a guild, creating the guild when missing."""
    guild, _created = Guild.objects.get_or_create(
        discord_id=discord_id, defaults={'name': 'Seven'})
    GuildGame.objects.update_or_create(
        guild=guild, slug=slug, defaults={'enabled': True})
    return guild


class NewCommandTests(NoDiscordMixin, TransactionTestCase):
    def setUp(self):
        self.interaction = FakeInteraction(user=FakeUser(42, 'user42'),
                                           guild=FakeGuild(7, 'Seven'),
                                           channel_id=100)

    def test_it_opens_a_match_in_the_channel(self):
        enable_game()
        run(MatchCog.new, self.interaction, 'card-sample-game', None, UndoPolicy.SAFE)

        match = Match.objects.get()
        self.assertEqual(match.channel_id, 100)
        self.assertEqual(match.guild.discord_id, 7)
        self.assertEqual(match.seats.get(position=0).player.discord_user_id,
                         42)
        self.assertTrue(match.outbox.filter(kind='board_update').exists())
        self.assertIn('opened',
                      self.interaction.followup.sent[0]['content'])

    def test_it_records_the_name_and_the_server_name(self):
        enable_game()
        self.interaction = FakeInteraction(
            user=FakeUser(42, 'user42', display_name='Wendy'),
            guild=FakeGuild(7, 'Seven'), channel_id=100)

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE, name='Friday table')

        match = Match.objects.get()
        self.assertEqual(match.name, 'Friday table')
        self.assertEqual(match.seats.get(position=0).display_name, 'Wendy')

    def test_an_unknown_game_is_refused(self):
        run(MatchCog.new, self.interaction, 'chess', None, UndoPolicy.SAFE)

        self.assertFalse(Match.objects.exists())
        self.assertIn('not installed',
                      self.interaction.followup.sent[0]['content'])

    def test_a_table_too_large_is_refused(self):
        enable_game()
        run(MatchCog.new, self.interaction, 'card-sample-game', 9, UndoPolicy.SAFE)

        self.assertFalse(Match.objects.exists())
        self.assertIn('seats',
                      self.interaction.followup.sent[0]['content'])

    def test_the_guild_default_channel_is_used(self):
        guild = enable_game()
        guild.default_channel_id = 200
        guild.save(update_fields=['default_channel_id'])
        self.interaction.guild = FakeGuild(
            7, 'Seven', channels={200: FakeChannel(200)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertEqual(Match.objects.get().channel_id, 200)

    def test_an_explicit_channel_overrides_the_default(self):
        guild = enable_game()
        guild.default_channel_id = 200
        guild.save(update_fields=['default_channel_id'])
        self.interaction.guild = FakeGuild(
            7, 'Seven', channels={200: FakeChannel(200)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE, channel=FakeChannel(300))

        self.assertEqual(Match.objects.get().channel_id, 300)

    def test_an_unusable_default_falls_back_to_the_current_channel(self):
        guild = enable_game()
        guild.default_channel_id = 999
        guild.save(update_fields=['default_channel_id'])
        self.interaction.guild = FakeGuild(
            7, 'Seven', channels={999: FakeThread(999, parent_id=100)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertEqual(Match.objects.get().channel_id, 100)

    def test_the_guild_default_ping_role_is_stored(self):
        guild = enable_game()
        guild.default_ping_role_id = 55
        guild.save(update_fields=['default_ping_role_id'])
        self.interaction.guild = FakeGuild(
            7, 'Seven', roles={55: FakeRole(55)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertEqual(Match.objects.get().ping_role_id, 55)

    def test_an_explicit_ping_role_overrides_the_default(self):
        guild = enable_game()
        guild.default_ping_role_id = 55
        guild.save(update_fields=['default_ping_role_id'])
        self.interaction.guild = FakeGuild(
            7, 'Seven', roles={55: FakeRole(55)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE, ping=FakeRole(66))

        self.assertEqual(Match.objects.get().ping_role_id, 66)

    def test_a_live_table_can_start_without_turn_pings(self):
        enable_game()

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE, turn_pings=False)

        self.assertFalse(Match.objects.get().turn_pings)

    def test_a_game_that_was_never_enabled_is_refused(self):
        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertFalse(Match.objects.exists())
        self.assertIn('not available',
                      self.interaction.followup.sent[0]['content'])

    def test_the_game_default_channel_is_used(self):
        guild = enable_game()
        GuildGame.objects.update_or_create(
            guild=guild, slug='card-sample-game',
            defaults={'enabled': True, 'default_channel_id': 200})
        self.interaction.guild = FakeGuild(
            7, 'Seven', channels={200: FakeChannel(200)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertEqual(Match.objects.get().channel_id, 200)

    def test_the_game_default_ping_role_is_stored(self):
        guild = enable_game()
        GuildGame.objects.update_or_create(
            guild=guild, slug='card-sample-game',
            defaults={'enabled': True, 'default_ping_role_id': 55})
        self.interaction.guild = FakeGuild(
            7, 'Seven', roles={55: FakeRole(55)})

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertEqual(Match.objects.get().ping_role_id, 55)

    def test_a_match_cannot_be_opened_inside_a_thread(self):
        thread = FakeThread(900, parent_id=100)
        self.interaction = FakeInteraction(
            user=FakeUser(42, 'user42'), guild=FakeGuild(7, 'Seven'),
            channel=thread)

        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        self.assertFalse(Match.objects.exists())
        self.assertIn('thread',
                      self.interaction.followup.sent[0]['content'])

    def test_creating_a_match_does_not_create_a_thread(self):
        enable_game()
        run(MatchCog.new, self.interaction, 'card-sample-game', None,
            UndoPolicy.SAFE)

        match = Match.objects.get()
        self.assertEqual(match.channel_id, 100)
        self.assertIsNone(match.thread_id)
        self.assertIsNone(match.message_id)


class AutocompleteTests(NoDiscordMixin, TransactionTestCase):
    def test_the_enabled_games_are_offered(self):
        enable_game()
        interaction = FakeInteraction(user=FakeUser(42, 'user42'),
                                      guild=FakeGuild(7, 'Seven'),
                                      channel_id=100)

        choices = asyncio.run(game_autocomplete(interaction, 'card'))

        self.assertEqual([choice.value for choice in choices], ['card-sample-game'])

    def test_a_disabled_game_is_not_offered(self):
        interaction = FakeInteraction(user=FakeUser(42, 'user42'),
                                      guild=FakeGuild(7, 'Seven'),
                                      channel_id=100)

        choices = asyncio.run(game_autocomplete(interaction, 'card'))

        self.assertEqual(choices, [])

    def test_a_match_is_offered_by_its_label(self):
        match, players = bot_match()
        interaction = interaction_for(players[0], match)

        choices = asyncio.run(match_autocomplete(interaction, ''))

        self.assertEqual([choice.value for choice in choices],
                         [str(match.pk)])
        self.assertIn('Card Sample Game', choices[0].name)

    def test_a_thread_match_is_not_offered_in_the_parent(self):
        match, _players = bot_match()
        match.thread_id = 700
        match.save(update_fields=['thread_id'])

        self.assertEqual(open_matches(match.guild.discord_id, 700), [match])
        self.assertEqual(open_matches(match.guild.discord_id, 100), [])

    def test_a_fallen_back_thread_match_is_offered_in_the_parent(self):
        match, _players = bot_match()
        match.thread_id = 700
        match.thread_missing = True
        match.save(update_fields=['thread_id', 'thread_missing'])

        self.assertEqual(open_matches(match.guild.discord_id, 100), [match])


class SeatingCommandTests(NoDiscordMixin, TransactionTestCase):
    def test_a_guest_takes_the_free_seat(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match)

        run(MatchCog.join, interaction, None)

        self.assertEqual(match.seats.get(position=1).player, guest)
        self.assertIn('Seat 2', interaction.followup.sent[0]['content'])

    def test_a_joined_player_keeps_their_server_name(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match, display_name='Guest name')

        run(MatchCog.join, interaction, None)

        seat = match.seats.get(position=1)
        self.assertEqual(seat.display_name, 'Guest name')

    def test_a_manager_fills_every_free_seat(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match, manage_guild=True)

        run(MatchCog.fill, interaction, None)

        self.assertEqual(match.seats.get(position=1).player, guest)
        self.assertIn('Filled seats 2',
                      interaction.followup.sent[0]['content'])

    def test_an_ordinary_player_cannot_fill_seats(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match)

        run(MatchCog.fill, interaction, None)

        self.assertIsNone(match.seats.get(position=1).player)
        self.assertIn('server manager',
                      interaction.followup.sent[0]['content'])

    def test_a_match_can_be_named_by_its_label(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match)

        run(MatchCog.join, interaction, match_label(match))

        self.assertEqual(match.seats.get(position=1).player, guest)

    def test_a_started_match_refuses_a_new_seat(self):
        match, _players = bot_match()
        outsider = discord_player(44, 'user44')
        interaction = interaction_for(outsider, match)

        run(MatchCog.join, interaction, None)

        self.assertIn('not open',
                      interaction.followup.sent[0]['content'])

    def test_a_seat_can_be_left_before_the_start(self):
        match, _host, guest = setup_match()
        matches.join_match(match.pk, guest)
        interaction = interaction_for(guest, match)

        run(MatchCog.leave, interaction, None)

        self.assertFalse(match.seats.filter(player=guest).exists())
        self.assertIn('free', interaction.followup.sent[0]['content'])

    def test_every_seat_must_be_taken(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match)

        run(MatchCog.start, interaction, None)

        self.assertIn('Every seat',
                      interaction.followup.sent[0]['content'])

    def test_a_full_table_starts(self):
        match, host, guest = setup_match()
        matches.join_match(match.pk, guest)
        interaction = interaction_for(host, match)

        run(MatchCog.start, interaction, None)

        match.refresh_from_db()
        self.assertEqual(match.status, MatchStatus.ACTIVE)
        self.assertIn('started', interaction.followup.sent[0]['content'])


@override_settings(WEB_BASE_URL='https://example.test')
class PlayCommandTests(NoDiscordMixin, TransactionTestCase):
    def setUp(self):
        self.match, self.players = bot_match()

    def test_act_opens_the_panel(self):
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.act, interaction, None)

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertTrue(any(message.get('embed')
                            for message in interaction.followup.sent))
        self.assertTrue(any(message.get('view')
                            for message in interaction.followup.sent))

    def test_private_shows_only_the_callers_information(self):
        mark_hand(self.match, 0, 'ZEBRA')
        mark_hand(self.match, 1, 'UNICORN')
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.private, interaction, None)

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        description = interaction.followup.sent[0]['embed'].description
        self.assertIn('ZEBRA', description)
        self.assertNotIn('UNICORN', description)

    def test_status_names_the_seats(self):
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.status, interaction, None)

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        embed = interaction.followup.sent[0]['embed']
        self.assertIn('Seats', [field.name for field in embed.fields])

    def test_board_queues_a_refresh(self):
        before = self.match.outbox.filter(kind='board_update').count()
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.board, interaction, None)

        self.assertEqual(self.match.outbox.filter(
            kind='board_update').count(), before + 1)
        self.assertIn('Refreshing',
                      interaction.followup.sent[0]['content'])

    def test_undo_explains_a_reveal(self):
        player = self.match.active_seat.player
        play_first(self.match, player)
        interaction = interaction_for(player, self.match)

        run(MatchCog.undo, interaction, None)

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('only a host',
                      interaction.followup.sent[0]['content'])

    def test_no_match_here_is_refused(self):
        interaction = interaction_for(self.players[0], self.match,
                                      channel_id=999)

        run(MatchCog.status, interaction, None)

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('No match is open',
                      interaction.followup.sent[0]['content'])



class HostCommandTests(NoDiscordMixin, TransactionTestCase):
    def test_a_host_closes_the_match(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match)

        run(MatchCog.close, interaction, None)

        match.refresh_from_db()
        self.assertEqual(match.status, MatchStatus.FINISHED)
        self.assertIn('closed', interaction.followup.sent[0]['content'])

    def test_a_guest_cannot_close(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match)

        run(MatchCog.close, interaction, None)

        self.assertIn('Only the host',
                      interaction.followup.sent[0]['content'])

    def test_a_discord_manager_starts_someone_elses_table(self):
        match, _host, guest = setup_match()
        matches.join_match(match.pk, guest)
        interaction = interaction_for(guest, match, manage_guild=True)

        run(MatchCog.start, interaction, None)

        match.refresh_from_db()
        self.assertEqual(match.status, MatchStatus.ACTIVE)

    def test_a_host_upgrades_a_setup_match(self):
        match, host, _guest = setup_match()
        match.rules_version = 0
        match.save(update_fields=['rules_version'])
        interaction = interaction_for(host, match)

        run(MatchCog.upgrade, interaction, None)

        match.refresh_from_db()
        self.assertEqual(match.rules_version, CardSampleGame.version)
        self.assertIn('installed rules',
                      interaction.followup.sent[0]['content'])

    def test_a_guest_cannot_upgrade(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match)

        run(MatchCog.upgrade, interaction, None)

        self.assertIn('Only the host',
                      interaction.followup.sent[0]['content'])

    def test_a_host_turns_turn_pings_off(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match)

        run(MatchCog.pings, interaction, None, False)

        match.refresh_from_db()
        self.assertFalse(match.turn_pings)
        self.assertIn('now off',
                      interaction.followup.sent[0]['content'])

    def test_a_host_reads_turn_pings_without_changing_them(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match)

        run(MatchCog.pings, interaction, None)

        match.refresh_from_db()
        self.assertTrue(match.turn_pings)
        self.assertIn('Turn pings are on.',
                      interaction.followup.sent[0]['content'])

    def test_a_guest_cannot_change_turn_pings(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match)

        run(MatchCog.pings, interaction, None, False)

        match.refresh_from_db()
        self.assertTrue(match.turn_pings)
        self.assertIn('Only the host',
                      interaction.followup.sent[0]['content'])


class ForcedUndoTests(NoDiscordMixin, TransactionTestCase):
    def setUp(self):
        self.match, self.players = bot_match()

    def test_a_host_forces_an_undo_with_a_reason(self):
        play_first(self.match, self.players[0])
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.undo, interaction, None, True, 'oops')

        self.match.refresh_from_db()
        self.assertEqual(self.match.actions.get(seq=2).result,
                         {'forced': True, 'reason': 'oops'})
        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('Undone', interaction.followup.sent[0]['content'])

    def test_a_forced_undo_needs_a_reason(self):
        play_first(self.match, self.players[0])
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.undo, interaction, None, True, '')

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('reason', interaction.followup.sent[0]['content'])
        self.assertFalse(self.match.actions.filter(type='undo').exists())

    def test_a_guest_cannot_force_an_undo(self):
        play_first(self.match, self.players[0])
        interaction = interaction_for(self.players[1], self.match)

        run(MatchCog.undo, interaction, None, True, 'oops')

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('Only the host',
                      interaction.followup.sent[0]['content'])


class RedoCommandTests(NoDiscordMixin, TransactionTestCase):
    def setUp(self):
        self.match, self.players = bot_match()

    def test_a_host_redoes_an_undo(self):
        play_first(self.match, self.players[0])
        undo.undo_last_action(self.match.pk, self.players[0], force=True)
        interaction = interaction_for(self.players[0], self.match)

        run(MatchCog.redo, interaction, None)

        self.match.refresh_from_db()
        self.assertEqual(self.match.position, 1)
        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('Redone', interaction.followup.sent[0]['content'])

    def test_a_forced_redo_needs_a_reason(self):
        play_first(self.match, self.players[0])
        undo.undo_last_action(self.match.pk, self.players[0], force=True)
        interaction = interaction_for(self.players[1], self.match)

        run(MatchCog.redo, interaction, None, True, '')

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('reason', interaction.followup.sent[0]['content'])
        self.assertFalse(self.match.actions.filter(type='redo').exists())

    def test_a_guest_cannot_force_a_redo(self):
        play_first(self.match, self.players[0])
        undo.undo_last_action(self.match.pk, self.players[0], force=True)
        interaction = interaction_for(self.players[1], self.match)

        run(MatchCog.redo, interaction, None, True, 'oops')

        self.assertEqual(interaction.response.deferred, [{'ephemeral': True}])
        self.assertIn('Only the host',
                      interaction.followup.sent[0]['content'])


class ManagerCommandTests(NoDiscordMixin, TransactionTestCase):
    def test_any_match_command_seeds_a_discord_manager(self):
        match, _host, guest = setup_match()
        interaction = interaction_for(guest, match, manage_guild=True)

        run(MatchCog.join, interaction, None)

        self.assertTrue(permissions.is_guild_manager(match.guild, guest))

    def test_a_discord_manager_adds_a_manager(self):
        match, host, guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)
        member = FakeUser(guest.discord_user_id or 0,
                          guest.discord_name or guest.username)

        run(ManagerCog.add, interaction, member, cog_class=ManagerCog)

        self.assertTrue(permissions.is_guild_manager(match.guild, guest))
        self.assertIn('may now manage',
                      interaction.followup.sent[0]['content'])

    def test_a_plain_player_cannot_add_a_manager(self):
        match, host, guest = setup_match()
        interaction = interaction_for(host, match)
        member = FakeUser(guest.discord_user_id or 0,
                          guest.discord_name or guest.username)

        run(ManagerCog.add, interaction, member, cog_class=ManagerCog)

        self.assertIn('Only a manager',
                      interaction.followup.sent[0]['content'])
        self.assertFalse(permissions.is_guild_manager(match.guild, guest))

    def test_removing_a_manager_reports_it(self):
        match, host, guest = setup_match()
        permissions.grant_manager(match.guild, guest)
        interaction = interaction_for(host, match, manage_guild=True)
        member = FakeUser(guest.discord_user_id or 0,
                          guest.discord_name or guest.username)

        run(ManagerCog.remove, interaction, member, cog_class=ManagerCog)

        self.assertFalse(permissions.is_guild_manager(match.guild, guest))
        self.assertIn('may no longer',
                      interaction.followup.sent[0]['content'])

    def test_a_discord_admin_keeps_the_permission(self):
        match, host, guest = setup_match()
        permissions.grant_manager(match.guild, guest)
        interaction = interaction_for(host, match, manage_guild=True)
        member = FakeUser(guest.discord_user_id or 0,
                          guest.discord_name or guest.username,
                          manage_guild=True)

        run(ManagerCog.remove, interaction, member, cog_class=ManagerCog)

        self.assertTrue(permissions.is_guild_manager(match.guild, guest))
        self.assertIn('in Discord',
                      interaction.followup.sent[0]['content'])

    def test_a_manager_sets_and_clears_the_default_channel(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.channel_set, interaction, FakeChannel(200),
            cog_class=ManagerCog)

        match.guild.refresh_from_db()
        self.assertEqual(match.guild.default_channel_id, 200)
        self.assertIn('New matches are played',
                      interaction.followup.sent[0]['content'])

        run(ManagerCog.channel_clear, interaction, cog_class=ManagerCog)
        match.guild.refresh_from_db()
        self.assertIsNone(match.guild.default_channel_id)

    def test_a_manager_sets_the_default_ping_role(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)
        role = FakeRole(300)

        run(ManagerCog.ping_set, interaction, role, cog_class=ManagerCog)

        match.guild.refresh_from_db()
        self.assertEqual(match.guild.default_ping_role_id, 300)
        self.assertIn('New matches ping', interaction.followup.sent[0]['content'])

    def test_a_manager_disables_threads(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.thread_off, interaction, cog_class=ManagerCog)

        match.guild.refresh_from_db()
        self.assertFalse(match.guild.thread_enabled)
        self.assertIn('stay in their channel',
                      interaction.followup.sent[0]['content'])

    def test_a_manager_sets_a_game_channel(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.channel_set, interaction, FakeChannel(200),
            game='card-sample-game', cog_class=ManagerCog)

        row = GuildGame.objects.get(guild=match.guild,
                                    slug='card-sample-game')
        self.assertEqual(row.default_channel_id, 200)
        self.assertFalse(row.enabled)
        self.assertIn('card-sample-game',
                      interaction.followup.sent[0]['content'])

    def test_a_manager_shows_a_game_channel(self):
        match, host, _guest = setup_match()
        GuildGame.objects.create(guild=match.guild, slug='card-sample-game',
                                 enabled=True, default_channel_id=200)
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.channel_show, interaction, game='card-sample-game',
            cog_class=ManagerCog)

        self.assertIn('<#200>', interaction.followup.sent[0]['content'])

    def test_a_manager_sets_a_game_ping_role(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.ping_set, interaction, FakeRole(300),
            game='card-sample-game', cog_class=ManagerCog)

        row = GuildGame.objects.get(guild=match.guild,
                                    slug='card-sample-game')
        self.assertEqual(row.default_ping_role_id, 300)
        self.assertFalse(row.enabled)

    def test_a_manager_sets_a_game_thread(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.thread_on, interaction, game='card-sample-game',
            cog_class=ManagerCog)

        row = GuildGame.objects.get(guild=match.guild,
                                    slug='card-sample-game')
        self.assertTrue(row.thread_enabled)
        self.assertFalse(row.enabled)

    def test_a_manager_sets_the_guild_public_display(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.public_on, interaction, cog_class=ManagerCog)

        match.guild.refresh_from_db()
        self.assertTrue(match.guild.public_display)
        self.assertIn('shown to visitors',
                      interaction.followup.sent[0]['content'])

    def test_a_manager_sets_a_game_public_display(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.public_on, interaction, game='card-sample-game',
            cog_class=ManagerCog)

        row = GuildGame.objects.get(guild=match.guild,
                                    slug='card-sample-game')
        self.assertTrue(row.public_display)
        self.assertFalse(row.enabled)

    def test_games_can_be_enabled_and_disabled(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.games_enable, interaction, 'card-sample-game',
            cog_class=ManagerCog)
        row = GuildGame.objects.get(guild=match.guild,
                                    slug='card-sample-game')
        self.assertTrue(row.enabled)

        run(ManagerCog.games_disable, interaction, 'card-sample-game',
            cog_class=ManagerCog)
        row.refresh_from_db()
        self.assertFalse(row.enabled)

    def test_games_list_reports_the_state(self):
        match, host, _guest = setup_match()
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.games_list, interaction, cog_class=ManagerCog)

        content = interaction.followup.sent[0]['content']
        self.assertIn('card-sample-game', content)
        self.assertIn('disabled', content)

    def test_games_reset_deletes_the_rows(self):
        match, host, _guest = setup_match()
        GuildGame.objects.create(guild=match.guild, slug='card-sample-game',
                                 enabled=True)
        interaction = interaction_for(host, match, manage_guild=True)

        run(ManagerCog.games_reset, interaction, cog_class=ManagerCog)

        self.assertFalse(GuildGame.objects.filter(guild=match.guild).exists())
        self.assertIn('default',
                      interaction.followup.sent[0]['content'])

