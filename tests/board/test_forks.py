"""Tests for the superuser-only sandbox fork endpoint."""

from django.test import TestCase, override_settings
from django.urls import reverse

from games.models import Match, OutboxMessage
from games.services.projections import render_model
from tests.factories import make_player, play_first, started_match


def url(name, match):
    return reverse(f'board:{name}', args=[match.pk])


@override_settings(DEBUG=True)
class ForkEndpointTests(TestCase):
    def setUp(self):
        self.match, self.players = started_match()
        self.match = play_first(self.match, self.players[0])
        self.admin = make_player('fork-admin')
        self.admin.is_superuser = True
        self.admin.is_staff = True
        self.admin.save(update_fields=['is_superuser', 'is_staff'])
        self.client.force_login(self.admin)

    def test_a_superuser_can_fork_and_play_a_sandbox(self):
        response = self.client.post(url('match_fork', self.match),
                                    {'position': self.match.position})
        self.assertEqual(response.status_code, 302)
        sandbox = Match.objects.get(is_sandbox=True)
        self.assertEqual(sandbox.host, self.admin)
        self.assertContains(self.client.get(url('match', sandbox)),
                            'Sandbox fork')
        self.assertFalse(OutboxMessage.objects.filter(match=sandbox).exists())

        option = render_model(sandbox, self.admin).actions[0]
        params = {param.key: param.options[0] for param in option.params}
        self.client.post(url('match_act', sandbox), {
            'action_id': option.id,
            'version': sandbox.version,
            **params,
        })
        sandbox.refresh_from_db()
        self.assertEqual(sandbox.version, 1)
        self.assertFalse(OutboxMessage.objects.filter(match=sandbox).exists())

    def test_a_non_superuser_cannot_fork(self):
        self.client.force_login(self.players[0])

        response = self.client.post(url('match_fork', self.match),
                                    {'position': self.match.position})

        self.assertEqual(response.status_code, 404)

    def test_a_non_superuser_cannot_open_a_sandbox(self):
        self.client.post(url('match_fork', self.match),
                         {'position': self.match.position})
        sandbox = Match.objects.get(is_sandbox=True)
        self.client.force_login(self.players[0])

        self.assertEqual(self.client.get(
            url('match', sandbox)).status_code, 404)

    @override_settings(DEBUG=False)
    def test_a_superuser_can_fork_without_debug(self):
        response = self.client.post(url('match_fork', self.match),
                                    {'position': self.match.position})

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Match.objects.filter(is_sandbox=True).exists())
