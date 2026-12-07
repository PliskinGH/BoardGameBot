"""Read and write match bundles in ZIP, gzip or plain JSON containers."""

from __future__ import annotations

import gzip
import io
import json
import zipfile
from pathlib import Path
from typing import Any, Literal, TextIO, cast

from .bundles import BundleError


BundleFormat = Literal['zip', 'gzip', 'json']
BUNDLE_MEMBER = 'match.json'
GZIP_MAGIC = b'\x1f\x8b'
ZIP_MAGIC = b'PK'
BUNDLE_CONTENT_TYPES = {
    'zip': 'application/zip',
    'gzip': 'application/gzip',
    'json': 'application/json',
}
BUNDLE_EXTENSIONS = {
    'zip': '.zip',
    'gzip': '.json.gz',
    'json': '.json',
}


def _dump(data: Any, handle: TextIO) -> None:
    json.dump(data, handle, indent=2, ensure_ascii=False, default=str)


def _load(handle: TextIO) -> dict[str, Any]:
    try:
        data = json.load(handle)
    except json.JSONDecodeError as error:
        raise BundleError(f'The bundle is not valid JSON: {error}') from error
    if not isinstance(data, dict):
        raise BundleError('The bundle root must be an object.')
    return data


def format_for_path(path: Path) -> BundleFormat:
    """Return the container selected by a path suffix."""
    name = path.name.lower()
    if name.endswith('.json.gz') or name.endswith('.gz'):
        return 'gzip'
    if name.endswith('.json'):
        return 'json'
    return 'zip'


def format_for_name(fmt: str) -> BundleFormat:
    """Validate an explicit format name."""
    if fmt in ('zip', 'gzip', 'json'):
        return cast(BundleFormat, fmt)
    raise BundleError(f'Unknown bundle format: {fmt}')


def _write_zip(handle: Any, data: Any) -> None:
    with zipfile.ZipFile(handle, 'w', zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        with archive.open(BUNDLE_MEMBER, 'w') as raw:
            with io.TextIOWrapper(raw, encoding='utf-8') as text:
                _dump(data, text)


def _write_gzip(handle: Any, data: Any) -> None:
    with gzip.GzipFile(fileobj=handle, mode='wb',
                       compresslevel=9) as raw:
        with io.TextIOWrapper(raw, encoding='utf-8') as text:
            _dump(data, text)


def bundle_bytes(data: Any, fmt: BundleFormat = 'zip') -> bytes:
    """Serialize a bundle into the requested container."""
    if fmt == 'json':
        return json.dumps(data, indent=2, ensure_ascii=False,
                          default=str).encode('utf-8')
    buffer = io.BytesIO()
    if fmt == 'zip':
        _write_zip(buffer, data)
    elif fmt == 'gzip':
        _write_gzip(buffer, data)
    else:
        raise BundleError(f'Unknown bundle format: {fmt}')
    return buffer.getvalue()


def write_bundle(path: Path, data: Any,
                 fmt: BundleFormat | None = None) -> None:
    """Write a bundle to ``path`` using its suffix or an explicit format."""
    selected = fmt or format_for_path(path)
    if selected == 'zip':
        with path.open('wb') as handle:
            _write_zip(handle, data)
    elif selected == 'gzip':
        with gzip.open(path, 'wt', encoding='utf-8',
                       compresslevel=9) as text:
            _dump(data, text)
    elif selected == 'json':
        with path.open('wt', encoding='utf-8') as text:
            _dump(data, text)
    else:
        raise BundleError(f'Unknown bundle format: {selected}')


def _read_zip_member(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        member = archive.open(BUNDLE_MEMBER)
    except KeyError as error:
        raise BundleError(
            f'The archive does not contain {BUNDLE_MEMBER}.') from error
    with member:
        with io.TextIOWrapper(member, encoding='utf-8') as text:
            return _load(text)


def read_bundle_bytes(raw: bytes) -> dict[str, Any]:
    """Read an uploaded bundle, detecting the container by its magic."""
    try:
        if raw.startswith(ZIP_MAGIC):
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                return _read_zip_member(archive)
        if raw.startswith(GZIP_MAGIC):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as compressed:
                with io.TextIOWrapper(compressed, encoding='utf-8') as text:
                    return _load(text)
        return _load(io.StringIO(raw.decode('utf-8')))
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError,
            RuntimeError, EOFError) as error:
        raise BundleError(f'Could not read the bundle: {error}') from error


def read_bundle(path: Path) -> dict[str, Any]:
    """Read a bundle file, detecting the container by its magic."""
    try:
        with path.open('rb') as probe:
            magic = probe.read(4)
        if magic.startswith(ZIP_MAGIC):
            with zipfile.ZipFile(path) as archive:
                return _read_zip_member(archive)
        if magic.startswith(GZIP_MAGIC):
            with gzip.open(path, 'rt', encoding='utf-8') as text:
                return _load(text)
        with path.open('rt', encoding='utf-8') as text:
            return _load(text)
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError,
            RuntimeError, EOFError) as error:
        raise BundleError(f'Could not read the bundle: {error}') from error
