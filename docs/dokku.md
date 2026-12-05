# Dokku deployment

This guide covers the private Dokku deployment of BoardGameBot. BGB uses two
Dokku apps:

- `boardgamebot` - the web and bot processes;
- `bgb-plugins` - the private pypiserver index for game plugins.

Pypiserver is created once. It is not deployed by GitHub Actions.

## BGB app

```sh
dokku apps:create boardgamebot
dokku postgres:create boardgamebot-db
dokku postgres:link boardgamebot-db boardgamebot
dokku redis:create boardgamebot-redis
dokku redis:link boardgamebot-redis boardgamebot
dokku domains:add boardgamebot boardgamebot.example.com
```

`postgres:link` and `redis:link` set `DATABASE_URL` and `REDIS_URL`. Set the
remaining variables from `.env.example`:

```sh
dokku config:set boardgamebot \
  SECRET_KEY="$(openssl rand -hex 32)" \
  DEBUG=False \
  ALLOWED_HOSTS=boardgamebot.example.com \
  WEB_BASE_URL=https://boardgamebot.example.com \
  DISCORD_TOKEN=replace-me \
  DISCORD_CLIENT_ID=replace-me \
  DISCORD_CLIENT_SECRET=replace-me
```

`TEST_GUILD_ID` and `DISCORD_REDIRECT_URI` may be omitted; the redirect URI
defaults to `/discord/callback/` on the running site.

The certificate comes after the first deploy, not before it: the vhost is
generated during the deploy, and a certificate issued before that leaves the
vhost without a TLS block. Run `dokku letsencrypt:enable boardgamebot`; add
`--force` if the app was already deployed once without a certificate.

## Enabling the deployment

1. Enable GitHub actions.
2. Add the repository secrets `DOKKU_GIT_REMOTE` and `DOKKU_SSH_PRIVATE_KEY` to the `boardgamebot` GitHub environment.
3. Push BGB to `main`.

The dokku.yml workflow should deploy the app to Dokku.

## Private plugin index (bgb-plugins app)

Generate one token and save it in a password manager:

```sh
PLUGIN_TOKEN="$(openssl rand -hex 32)"
printf '%s\n' "$PLUGIN_TOKEN"
```

BGB and pypiserver both use it; the uploader username is `__token__`.

Create the app, give it persistent storage and attach the domain:

```sh
dokku apps:create bgb-plugins
sudo mkdir -p /var/lib/dokku/data/storage/bgb-plugins/packages
printf '%s\n' "$PLUGIN_TOKEN" |
  sudo htpasswd -ci /var/lib/dokku/data/storage/bgb-plugins/.htpasswd __token__
sudo chown -R dokku:dokku /var/lib/dokku/data/storage/bgb-plugins
dokku storage:mount bgb-plugins /var/lib/dokku/data/storage/bgb-plugins:/data
dokku domains:add bgb-plugins bgb-plugins.example.com
```

Build a small local image once, without a GitHub repository:

```sh
mkdir -p /tmp/pypiserver
cat >/tmp/pypiserver/Dockerfile <<'EOF'
FROM pypiserver/pypiserver:latest
CMD ["run", "-P", "/data/.htpasswd", "-a", "update,download", "--fallback-url", "https://pypi.org/simple", "--overwrite", "/data/packages"]
EOF
sudo docker build -t pypiserver-bgb:1 /tmp/pypiserver
dokku git:from-image bgb-plugins pypiserver-bgb:1
dokku ps:report bgb-plugins
```

`--overwrite` allows a package version to be uploaded again over its existing
files.

Enable the certificate only once the app is running. The vhost is generated
during the first deploy; a certificate issued before that leaves the vhost
without a TLS block, so HTTPS falls through to the default server and the TLS
handshake fails with `unrecognized name`:

```sh
dokku letsencrypt:enable bgb-plugins
```

If the app already has a vhost without TLS, re-run it with `--force`, which
reinstalls the certificate and rewrites the vhost:

```sh
dokku letsencrypt:enable --force bgb-plugins
```

Set the BGB app's plugin variables:

```sh
dokku config:set boardgamebot \
  BGB_PLUGIN_INDEX_URL=https://bgb-plugins.example.com/simple/ \
  BGB_PLUGIN_INDEX_USERNAME=__token__ \
  BGB_PLUGIN_INDEX_PASSWORD="$PLUGIN_TOKEN" \
  BGB_PLUGIN_PACKAGE_PREFIX=bgb-plugin- \
  BGB_PLUGIN_FALLBACK_INDEX_URL=https://pypi.org/simple/
```

`BGB_PLUGIN_PACKAGE_PREFIX` selects `bgb-plugin-*` packages while excluding
`bgb-engine`.

`bin/post_compile` runs during the Dokku build and installs every package
currently listed by the configured index. New plugins therefore require no
change to `pyproject.toml` or `uv.lock`. Confirm that the selected builder
exposes these variables during the build; otherwise pass them as build
arguments or use a Dockerfile build stage. If a later build or release step runs
`uv sync`, use `--inexact` so dynamically installed plugins are not removed.

The index URL is `https://bgb-plugins.example.com/simple/`. The upload URL is
`https://bgb-plugins.example.com/`.

Rotate the token by generating a new value and updating the `__token__`
htpasswd entry, the `PYPISERVER_TOKEN` repository secret and the BGB app's
`BGB_PLUGIN_INDEX_PASSWORD`:

```sh
NEW_PLUGIN_TOKEN="$(openssl rand -hex 32)"
printf '%s\n' "$NEW_PLUGIN_TOKEN" |
  sudo htpasswd -i /var/lib/dokku/data/storage/bgb-plugins/.htpasswd __token__
```

## Publishing a plugin to bgb-plugins

Upload a plugin from its repository with:

```sh
uv build
uv publish \
  --publish-url https://bgb-plugins.example.com/ \
  --token "$PLUGIN_TOKEN" \
  dist/*
```

If pypiserver rejects `uv publish`, use `twine upload` against the same URL:

```sh
twine upload \
  --repository-url https://bgb-plugins.example.com/ \
  --username __token__ \
  --password "$PLUGIN_TOKEN" \
  dist/*
```

With `--overwrite`, either command replaces the files of an existing version.
No package deletion is needed. Clients may still cache the old wheel, so
publishing a new version remains the safer option when possible.

A plugin repository can publish through the BGB reusable workflow
`.github/workflows/publish-plugin.yml`. The caller provides:

- `PYPISERVER_UPLOAD_URL` as a repository variable, passed as the workflow's
  `publish_url` input;
- `PYPISERVER_TOKEN` as a repository secret, passed as `PUBLISH_TOKEN`;
- optionally `PUBLISH_USERNAME` and `PUBLISH_PASSWORD` instead of a token;
- optionally `trusted_publishing` for PyPI trusted publishing.

To rebuild the BGB host after a successful publish, set the workflow input
`rebuild_app` to the Dokku app name and provide the rebuild secrets:

```yaml
jobs:
  publish:
    uses: boardgamebot/.github/workflows/publish-plugin.yml@main
    with:
      publish_url: ${{ vars.PYPISERVER_UPLOAD_URL }}
      rebuild_app: boardgamebot
    secrets:
      PUBLISH_TOKEN: ${{ secrets.PYPISERVER_TOKEN }}
      DOKKU_SSH_TARGET: ${{ secrets.DOKKU_SSH_TARGET }}
      DOKKU_SSH_PRIVATE_KEY: ${{ secrets.DOKKU_SSH_PRIVATE_KEY }}
      DOKKU_SSH_KNOWN_HOSTS: ${{ secrets.DOKKU_SSH_KNOWN_HOSTS }}
```

`DOKKU_SSH_TARGET` is the Dokku SSH target, `DOKKU_SSH_PRIVATE_KEY` is the
private key allowed to run `ps:rebuild`, and `DOKKU_SSH_KNOWN_HOSTS` is the
pinned host key. The rebuild runs `ps:rebuild <rebuild_app>` over SSH after the
wheel is published. If `rebuild_app` is empty, or the SSH secrets are missing,
the rebuild is skipped.

There is no GitHub environment requirement for publication. The reusable
workflow has no test steps; the caller is responsible for running its checks
first.