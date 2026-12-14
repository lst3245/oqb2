"""Header sizes and preview cache tokens. No app, no database."""
import os
import struct
import tempfile
import time
import unittest

from app.image_meta import (
    apply_sheet_widths, cache_control, clear_cache, file_token, image_info,
    read_image_size, sheet_width_css, version_token,
)


def _png(width, height):
    # The reader only needs the signature and the IHDR width/height.
    return (
        b'\x89PNG\r\n\x1a\n'
        + struct.pack('>I', 13)
        + b'IHDR'
        + struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    )


def _gif(width, height):
    return b'GIF89a' + struct.pack('<HH', width, height) + b'\x00'


def _write(path, data):
    with open(path, 'wb') as fh:
        fh.write(data)


def _jpeg(width, height):
    # APP0 then SOF0, so the scanner has to skip a length-prefixed segment.
    app_body = b'\x00' * 8
    app0 = b'\xff\xe0' + struct.pack('>H', 2 + len(app_body)) + app_body
    sof_body = struct.pack('>BHHB', 8, height, width, 1) + bytes((1, 0x11, 0))
    sof = b'\xff\xc0' + struct.pack('>H', 2 + len(sof_body)) + sof_body
    return b'\xff\xd8' + app0 + sof + b'\xff\xd9'


class HeaderTests(unittest.TestCase):
    def test_png_gif_and_jpeg_sizes(self):
        with tempfile.TemporaryDirectory() as folder:
            png = os.path.join(folder, 'a.png')
            gif = os.path.join(folder, 'a.gif')
            jpg = os.path.join(folder, 'a.jpg')
            other = os.path.join(folder, 'a.bin')
            _write(png, _png(2022, 513))
            _write(gif, _gif(40, 30))
            _write(jpg, _jpeg(800, 600))
            _write(other, b'not an image, really')
            self.assertEqual(read_image_size(png), (2022, 513))
            self.assertEqual(read_image_size(gif), (40, 30))
            self.assertEqual(read_image_size(jpg), (800, 600))
            self.assertIsNone(read_image_size(other))
            self.assertIsNone(read_image_size(os.path.join(folder, 'missing.png')))

    def test_truncated_png_is_not_a_size(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'short.png')
            _write(path, b'\x89PNG\r\n\x1a\n')
            self.assertIsNone(read_image_size(path))


class TokenTests(unittest.TestCase):
    def test_token_tracks_mtime_and_size(self):
        self.assertEqual(version_token(255, 16), 'ff-10')
        self.assertNotEqual(version_token(255, 16), version_token(256, 16))
        self.assertNotEqual(version_token(255, 16), version_token(255, 17))

    def test_cache_control_keeps_only_a_matching_token(self):
        self.assertEqual(
            cache_control('abc', 'abc'),
            'private, max-age=604800, immutable',
        )
        self.assertEqual(cache_control(None, 'abc'), 'private, no-cache')
        self.assertEqual(cache_control('', 'abc'), 'private, no-cache')
        self.assertEqual(cache_control('old', 'abc'), 'private, no-cache')
        self.assertEqual(cache_control('abc', None), 'private, no-cache')

    def test_file_token_none_when_missing(self):
        self.assertIsNone(file_token(os.path.join(tempfile.gettempdir(), 'oqb-no-such-image')))


class CacheTests(unittest.TestCase):
    def setUp(self):
        clear_cache()

    def test_reread_when_the_file_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'a.png')
            _write(path, _png(10, 20))
            first = image_info(7, path)
            self.assertEqual((first['w'], first['h']), (10, 20))
            again = image_info(7, path)
            self.assertEqual(again['v'], first['v'])
            self.assertEqual((again['w'], again['h']), (10, 20))

            _write(path, _png(30, 40))
            later = time.time_ns() + 5_000_000_000
            os.utime(path, ns=(later, later))
            changed = image_info(7, path)
            self.assertEqual((changed['w'], changed['h']), (30, 40))
            self.assertNotEqual(changed['v'], first['v'])

    def test_unknown_header_still_has_a_token(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'a.bin')
            _write(path, b'hello')
            info = image_info(8, path)
            self.assertIsNone(info['w'])
            self.assertIsNone(info['h'])
            self.assertTrue(info['v'])

    def test_missing_file_is_none(self):
        self.assertIsNone(image_info(9, os.path.join(tempfile.gettempdir(), 'oqb-no-such-image-2')))


class SheetWidthTests(unittest.TestCase):
    def test_sheet_width_css_uses_plain_width_and_max_width(self):
        self.assertEqual(sheet_width_css(2022, 2022), 'width:100%; max-width:2022px;')
        self.assertEqual(sheet_width_css(1011, 2022), 'width:50.0000%; max-width:1011px;')
        self.assertIsNone(sheet_width_css(None, 2022))
        self.assertIsNone(sheet_width_css(2022, 0))

    def test_apply_sheet_widths_scales_across_lists(self):
        stem = [{'id': 1, 'w': 2000, 'h': 400, 'v': 'a'}]
        part_a = [{'id': 2, 'w': 1000, 'h': 300, 'v': 'b'}]
        part_b = [{'id': 3, 'w': None, 'h': None, 'v': 'c'}]
        apply_sheet_widths([stem, part_a, part_b, None])
        self.assertEqual(stem[0]['width_css'], 'width:100%; max-width:2000px;')
        self.assertEqual(part_a[0]['width_css'], 'width:50.0000%; max-width:1000px;')
        self.assertNotIn('width_css', part_b[0])


if __name__ == '__main__':
    unittest.main()
