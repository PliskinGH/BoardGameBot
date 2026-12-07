"""Tests for the bundle container readers and writers."""

import io
import tempfile
import zipfile
from pathlib import Path

from django.test import SimpleTestCase

from games.services.bundle_io import (BUNDLE_MEMBER, BundleError, bundle_bytes,
                                      format_for_name, read_bundle,
                                      read_bundle_bytes, write_bundle)


DATA = {
    'schema': 1,
    'kind': 'bgb.match',
    'values': [{'index': index, 'text': 'repeat ' * 20}
               for index in range(50)],
}


class BundleIoTests(SimpleTestCase):
    def test_zip_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'match.zip'
            write_bundle(path, DATA)

            self.assertTrue(zipfile.is_zipfile(path))
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(archive.namelist(), [BUNDLE_MEMBER])
            self.assertEqual(read_bundle(path), DATA)

    def test_bytes_round_trip_for_every_format(self):
        for fmt in ('zip', 'gzip', 'json'):
            with self.subTest(fmt=fmt):
                raw = bundle_bytes(DATA, fmt)
                self.assertEqual(read_bundle_bytes(raw), DATA)

    def test_legacy_paths_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            for fmt, name in [('gzip', 'match.json.gz'),
                              ('json', 'match.json')]:
                with self.subTest(fmt=fmt):
                    path = Path(directory) / name
                    write_bundle(path, DATA, fmt)
                    self.assertEqual(read_bundle(path), DATA)

    def test_an_unknown_suffix_defaults_to_zip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'match.bin'
            write_bundle(path, DATA)

            self.assertTrue(zipfile.is_zipfile(path))
            self.assertEqual(read_bundle(path), DATA)

    def test_unknown_explicit_format_is_refused(self):
        with self.assertRaises(BundleError):
            bundle_bytes(DATA, 'rar')  # type: ignore[arg-type]
        with self.assertRaises(BundleError):
            format_for_name('rar')

    def test_zip_without_the_member_is_refused(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('other.json', '{}')

        with self.assertRaises(BundleError):
            read_bundle_bytes(buffer.getvalue())

    def test_corrupt_and_invalid_payloads_are_refused(self):
        for raw in (b'PK\x03\x04broken', b'{not json',
                    b'\x1f\x8bnot gzip'):
            with self.subTest(raw=raw):
                with self.assertRaises(BundleError):
                    read_bundle_bytes(raw)

    def test_compression_reduces_a_repetitive_bundle(self):
        plain = bundle_bytes(DATA, 'json')
        compressed = bundle_bytes(DATA, 'zip')

        self.assertLess(len(compressed), len(plain))
