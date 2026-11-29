"""Install every game plugin listed by a private package index."""

import base64
import logging
import os
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Final
from urllib.parse import quote, unquote, urlparse, urlunparse
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

DEFAULT_FALLBACK_INDEX: Final = 'https://pypi.org/simple'
INDEX_TIMEOUT_SECONDS: Final = 30

INDEX_URL_ENV: Final = 'BGB_PLUGIN_INDEX_URL'
INDEX_USERNAME_ENV: Final = 'BGB_PLUGIN_INDEX_USERNAME'
INDEX_PASSWORD_ENV: Final = 'BGB_PLUGIN_INDEX_PASSWORD'
PACKAGE_PREFIX_ENV: Final = 'BGB_PLUGIN_PACKAGE_PREFIX'
FALLBACK_INDEX_ENV: Final = 'BGB_PLUGIN_FALLBACK_INDEX_URL'


class _SimpleIndexParser(HTMLParser):
    """Collect the package names linked from a simple index page."""

    def __init__(self) -> None:
        super().__init__()
        self.names: set[str] = set()

    def handle_starttag(self, tag: str,
                        attrs: list[tuple[str, str | None]]) -> None:
        if tag != 'a':
            return
        href = dict(attrs).get('href')
        if not href:
            return
        path = urlparse(href).path.rstrip('/')
        name = unquote(path.rsplit('/', 1)[-1])
        if name and name != 'simple':
            self.names.add(name)


def package_names(html: str, prefix: str = '') -> list[str]:
    """Return the package names in an index page, optionally filtered."""
    parser = _SimpleIndexParser()
    parser.feed(html)
    wanted = prefix.casefold()
    return sorted(name for name in parser.names
                  if not wanted or name.casefold().startswith(wanted))


def _auth_header(username: str, password: str) -> dict[str, str]:
    """Return the basic-auth header for a private index."""
    if not username and not password:
        return {}
    if not username or not password:
        raise ValueError('A plugin index username and password must both be set.')
    token = base64.b64encode(f'{username}:{password}'.encode()).decode()
    return {'Authorization': f'Basic {token}'}


def fetch_index(url: str, username: str = '', password: str = '') -> str:
    """Read the simple index page, authenticating when credentials are set."""
    request = Request(url, headers={'Accept': 'text/html',
                                    **_auth_header(username, password)})
    with urlopen(request, timeout=INDEX_TIMEOUT_SECONDS) as response:
        charset = response.headers.get_content_charset() or 'utf-8'
        return response.read().decode(charset)


def _authenticated_url(url: str, username: str, password: str) -> str:
    """Put the credentials into an index URL for uv's resolver."""
    if not username and not password:
        return url
    _auth_header(username, password)
    parsed = urlparse(url)
    credentials = (f'{quote(username, safe="")}:{quote(password, safe="")}'
                   f'@{parsed.netloc}')
    return urlunparse(parsed._replace(netloc=credentials))


def install_plugins(names: list[str], *, index_url: str,
                    fallback_url: str = DEFAULT_FALLBACK_INDEX,
                    username: str = '', password: str = '') -> None:
    """Install the named plugins and their dependencies into this Python."""
    if not names:
        logger.info('The plugin index contains no game packages.')
        return
    index = _authenticated_url(index_url, username, password)
    with tempfile.TemporaryDirectory() as directory:
        requirements = Path(directory) / 'plugins.txt'
        requirements.write_text('\n'.join(names) + '\n', encoding='utf-8')
        command = [
            'uv', 'pip', 'install',
            '--python', sys.executable,
            '--index', index,
            '--default-index', fallback_url,
            '-r', str(requirements),
        ]
        subprocess.run(command, check=True)


def main() -> int:
    """Install every plugin exposed by the configured index."""
    logging.basicConfig(level=logging.INFO,
                        format='%(levelname)s %(name)s: %(message)s')
    index_url = os.environ.get(INDEX_URL_ENV, '').strip()
    if not index_url:
        logger.info('%s is not set; no game plugins to install.',
                    INDEX_URL_ENV)
        return 0
    prefix = os.environ.get(PACKAGE_PREFIX_ENV, '').strip()
    fallback_url = (os.environ.get(FALLBACK_INDEX_ENV)
                    or DEFAULT_FALLBACK_INDEX).strip()
    username = os.environ.get(INDEX_USERNAME_ENV, '').strip()
    password = os.environ.get(INDEX_PASSWORD_ENV, '').strip()
    try:
        html = fetch_index(index_url, username, password)
        names = package_names(html, prefix)
        install_plugins(names, index_url=index_url,
                        fallback_url=fallback_url,
                        username=username, password=password)
    except Exception as error:  # noqa: BLE001 - a build must report the cause
        logger.error('Could not install game plugins: %s', error)
        return 1
    logger.info('Installed game plugins: %s', ', '.join(names) or 'none')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
