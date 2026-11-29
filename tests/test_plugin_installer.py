"""Tests for the build-time plugin installer."""

from unittest import mock

from django.test import SimpleTestCase

from scripts import install_game_plugins as installer

INDEX = """
<html><body>
  <a href="/simple/bgb-example/">bgb-example</a>
  <a href="bgb-other/">bgb-other</a>
  <a href="/simple/">simple</a>
</body></html>
"""


class PluginInstallerTests(SimpleTestCase):
    def test_package_names_are_read_and_sorted(self):
        self.assertEqual(installer.package_names(INDEX),
                         ['bgb-example', 'bgb-other'])

    def test_a_prefix_filters_package_names(self):
        self.assertEqual(installer.package_names(INDEX, 'bgb-example'),
                         ['bgb-example'])

    def test_an_empty_index_does_not_invoke_uv(self):
        with mock.patch.object(installer.subprocess, 'run') as run:
            installer.install_plugins([], index_url='https://packages.test/simple/')

        run.assert_not_called()

    def test_install_uses_the_index_and_credentials(self):
        with mock.patch.object(installer.subprocess, 'run') as run:
            installer.install_plugins(
                ['bgb-example'],
                index_url='https://packages.test/simple/',
                username='user', password='secret')

        command = run.call_args.args[0]
        self.assertIn('--index', command)
        self.assertIn('https://user:secret@packages.test/simple/', command)
        self.assertTrue(run.call_args.kwargs['check'])

    def test_fetching_an_index_sends_basic_auth(self):
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.headers.get_content_charset.return_value = 'utf-8'
        response.read.return_value = INDEX.encode()

        with mock.patch.object(installer, 'urlopen',
                               return_value=response) as urlopen:
            html = installer.fetch_index('https://packages.test/simple/',
                                         'user', 'secret')

        self.assertEqual(html, INDEX)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.headers['Authorization'],
                         'Basic dXNlcjpzZWNyZXQ=')

    def test_no_configured_index_is_not_an_error(self):
        with mock.patch.dict(installer.os.environ, {}, clear=True), \
                mock.patch.object(installer.subprocess, 'run') as run:
            self.assertEqual(installer.main(), 0)

        run.assert_not_called()
