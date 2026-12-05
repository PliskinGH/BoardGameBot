"""Tests for the embeds the bot posts."""

import discord
from django.test import SimpleTestCase, TestCase

from bgb_engine.base import CardView, RenderModel, SeatView, ZoneView
from discordbot import embeds
from games.services.projections import render_model
from tests.discordbot.fakes import bot_match, mark_hand


def embed_text(embed: discord.Embed) -> str:
    """Return every text an embed displays."""
    parts = [embed.title or '', embed.description or '']
    footer = embed.footer
    if footer is not None:
        text = footer.text
        if text:
            parts.append(text)
    parts.extend((field.name or '') + (field.value or '')
                 for field in embed.fields)
    return ' '.join(parts)


class BoardEmbedTests(TestCase):
    def setUp(self):
        self.match, _players = bot_match()

    def test_the_error_embed_is_public_and_has_no_details(self):
        embed = embeds.game_error_embed(self.match, 'https://example.test/')

        text = embed_text(embed)
        self.assertIn('There is an internal error with the game.', text)
        self.assertIn('Please file a bug report.', text)
        self.assertEqual(embed.url, 'https://example.test/')
        self.assertNotIn('vertices', text)

    def test_the_public_board_keeps_the_hands_out(self):
        mark_hand(self.match, 0, 'ZEBRA')

        embed = embeds.board_embed(
            self.match, render_model(self.match, None), 'Card Sample Game',
            web_url='https://example.test/matches/1/')

        text = embed_text(embed)
        self.assertNotIn('ZEBRA', text)
        self.assertIn('Seats', text)
        self.assertEqual(embed.url, 'https://example.test/matches/1/')

    def test_the_title_uses_the_match_name(self):
        self.match.name = 'Friday table'
        self.match.save(update_fields=['name'])

        embed = embeds.board_embed(
            self.match, render_model(self.match, None), 'Card Sample Game')

        self.assertIn('Card Sample Game: Friday table', embed.title)

    def test_the_footer_uses_the_rules_version(self):
        self.match.version = 7
        self.match.rules_version = 3
        self.match.save(update_fields=['version', 'rules_version'])

        embed = embeds.board_embed(
            self.match, render_model(self.match, None), 'Card Sample Game')

        self.assertIn('rules v3', embed.footer.text)
        self.assertNotIn('rules v7', embed.footer.text)

    def test_the_private_embed_is_generic_and_hides_other_hands(self):
        mark_hand(self.match, 0, 'ZEBRA')
        mark_hand(self.match, 1, 'UNICORN')
        player = self.match.seats.get(position=0).player

        embed = embeds.private_embed(
            self.match, render_model(self.match, player), 'Card Sample Game')
        text = embed_text(embed)

        self.assertIn('private info', embed.title)
        self.assertIn('- ZEBRA', text)
        self.assertNotIn('UNICORN', text)
        self.assertNotIn('\N{EM DASH}', text)
        self.assertNotIn('\N{MIDDLE DOT}', text)

    def test_seat_lines_keep_the_label_chosen_by_the_game(self):
        model = RenderModel(seats=(SeatView(
            position=0, label='Faction: Shadows', color='blue'),))

        self.assertEqual(embeds.seat_lines(model),
                         ['**Faction: Shadows**'])

    def test_private_lines_bullet_each_card(self):
        model = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand', private=True,
            cards=(CardView(id='a', label='A'), CardView(id='b', label='B')),
        ),))

        self.assertEqual(embeds.private_lines(model),
                         ['**Your hand**', '- A', '- B'])

    def test_private_changes_only_list_changed_cards(self):
        before = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand', private=True,
            cards=(CardView(id='a', label='A'), CardView(id='b', label='B')),
        ),))
        after = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand', private=True,
            cards=(CardView(id='a', label='A'), CardView(id='c', label='C')),
        ),))

        self.assertEqual(embeds.private_changes(before, after),
                         ['**Your hand**', '- Added: C', '- Removed: B'])

    def test_private_changes_are_empty_when_nothing_changed(self):
        model = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand', private=True,
            cards=(CardView(id='a', label='A'),),
        ),))

        self.assertEqual(embeds.private_changes(model, model), [])

    def test_private_changes_embed_lists_the_changed_cards(self):
        before = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand', private=True,
            cards=(CardView(id='a', label='A'), CardView(id='b', label='B')),
        ),))
        after = RenderModel(zones=(ZoneView(
            kind='hand', label='Your hand', private=True,
            cards=(CardView(id='a', label='A'), CardView(id='c', label='C')),
        ),))

        embed = embeds.private_changes_embed(
            self.match, before, after, 'Card Sample Game')

        self.assertIsNotNone(embed)
        self.assertIn('private changes', embed.title)
        self.assertIn('- Added: C', embed.description)
        self.assertIn('- Removed: B', embed.description)

    def test_the_recap_lists_the_scores(self):
        embed = embeds.recap_embed(
            self.match, {'scores': [{'name': 'Wendy', 'coins': 3}]},
            'Card Sample Game')

        self.assertIn('Game over.', embed.description)
        self.assertIn('Wendy', embed.fields[0].value)
        self.assertIn('coins', embed.fields[0].value)

    def test_the_private_embed_shows_the_callers_cards(self):
        mark_hand(self.match, 0, 'ZEBRA')
        player = self.match.seats.get(position=0).player

        embed = embeds.private_embed(
            self.match, render_model(self.match, player), 'Card Sample Game')

        self.assertIn('ZEBRA', embed.description)
        self.assertIn('Your hand', embed.description)


class FitTests(SimpleTestCase):
    def test_an_oversized_embed_is_trimmed(self):
        embed = discord.Embed(title='t' * 500, description='d' * 5000)
        for _index in range(30):
            embed.add_field(name='n' * 300, value='v' * 2000)

        embeds.fit(embed)

        self.assertLessEqual(len(embed.fields), embeds.FIELD_LIMIT)
        for field in embed.fields:
            self.assertLessEqual(len(field.name or ''),
                                 embeds.FIELD_NAME_LIMIT)
            self.assertLessEqual(len(field.value or ''),
                                 embeds.FIELD_VALUE_LIMIT)

    def test_a_long_line_is_clipped(self):
        self.assertEqual(len(embeds.clip('x' * 100, 10)), 10)
        self.assertTrue(embeds.clip('x' * 100, 10).endswith('...'))
