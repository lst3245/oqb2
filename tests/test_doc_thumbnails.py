"""Pure-logic tests for DOC thumbnail crop helpers. No create_app(), no Word."""
import os
import shutil
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from unittest import mock

from PIL import Image

from app import word_com
from app.word_com import (
    ReusableWordSession,
    _compute_crop_box,
    _content_bbox,
    _text_area_px,
    strip_docx_header_footer_refs,
)

# A4 with 13 mm side margins, in points (Word PageSetup units).
_A4_13MM = {'page_width': 595.3, 'left': 36.85, 'right': 36.85, 'mirror': False}


class ComputeCropBoxTests(unittest.TestCase):
    def test_tight_crop_adds_pad_and_clamps(self):
        box = _compute_crop_box((1000, 800), (100, 40, 400, 200), pad=24,
                                symmetric_horizontal=False)
        self.assertEqual(box, (76, 16, 424, 224))

    def test_pad_clamped_to_image_bounds(self):
        box = _compute_crop_box((200, 100), (2, 1, 198, 99), pad=24,
                                symmetric_horizontal=False)
        self.assertEqual(box, (0, 0, 200, 100))

    def test_symmetric_horizontal_uses_smaller_margin(self):
        # 80 px left white, 20 px right white → crop 20-24? pad=8 →
        # side_crop = min(80, 20) - 8 = 12 from both sides.
        box = _compute_crop_box((200, 100), (80, 10, 180, 50), pad=8,
                                symmetric_horizontal=True)
        self.assertEqual(box, (12, 2, 188, 58))

    def test_text_area_width_independent_of_content(self):
        area = (62, 938)
        short = _compute_crop_box((1000, 1400), (62, 40, 400, 90), pad=24,
                                  symmetric_horizontal=False, text_area=area)
        wide = _compute_crop_box((1000, 1400), (62, 40, 930, 900), pad=24,
                                 symmetric_horizontal=True, text_area=area)
        self.assertEqual(short, (38, 16, 962, 114))
        self.assertEqual(short[2] - short[0], wide[2] - wide[0])

    def test_text_area_widens_for_ink_in_margin(self):
        box = _compute_crop_box((1000, 1400), (20, 40, 990, 90), pad=24,
                                symmetric_horizontal=False, text_area=(62, 938))
        self.assertEqual((box[0], box[2]), (0, 1000))


class TextAreaPxTests(unittest.TestCase):
    def test_a4_13mm_margins(self):
        x0, x1 = _text_area_px(1000, _A4_13MM, 0, 595.3)
        self.assertEqual((x0, x1), (62, 938))

    def test_none_without_page_setup(self):
        self.assertIsNone(_text_area_px(1000, None))
        self.assertIsNone(_text_area_px(1000, {'page_width': 0, 'left': 1, 'right': 1}))
        self.assertIsNone(_text_area_px(1000, {'page_width': 100, 'left': 60, 'right': 50}))

    def test_other_page_width_falls_back(self):
        self.assertIsNone(_text_area_px(1000, _A4_13MM, 0, 842.0))

    def test_mirror_margins_swap_on_even_pages(self):
        ps = {'page_width': 600.0, 'left': 90.0, 'right': 30.0, 'mirror': True}
        self.assertEqual(_text_area_px(600, ps, 0), (90, 570))
        self.assertEqual(_text_area_px(600, ps, 1), (30, 510))


class ContentBboxTests(unittest.TestCase):
    def test_drops_isolated_page_number(self):
        im = Image.new('RGB', (400, 600), (255, 255, 255))
        for x in range(40, 360):
            for y in range(30, 120):
                im.putpixel((x, y), (10, 10, 10))
        for x in range(190, 210):
            for y in range(570, 585):
                im.putpixel((x, y), (20, 20, 20))

        bbox = _content_bbox(im, 250)
        self.assertIsNotNone(bbox)
        left, top, right, bottom = bbox
        self.assertLess(bottom, 200)
        self.assertGreater(bottom, 110)
        self.assertLessEqual(top, 30)
        self.assertGreater(right, 350)
        self.assertLess(left, 45)

    def test_keeps_lower_block_outside_footer_zone(self):
        im = Image.new('RGB', (400, 600), (255, 255, 255))
        for x in range(40, 360):
            for y in range(20, 80):
                im.putpixel((x, y), (10, 10, 10))
        for x in range(40, 360):
            for y in range(250, 320):
                im.putpixel((x, y), (10, 10, 10))

        bbox = _content_bbox(im, 250)
        self.assertIsNotNone(bbox)
        _l, top, _r, bottom = bbox
        self.assertLessEqual(top, 20)
        self.assertGreaterEqual(bottom, 320)

    def test_full_page_body_is_kept(self):
        im = Image.new('RGB', (400, 600), (255, 255, 255))
        for x in range(40, 360):
            for y in range(20, 560):
                im.putpixel((x, y), (10, 10, 10))
        bbox = _content_bbox(im, 250)
        self.assertIsNotNone(bbox)
        _l, top, _r, bottom = bbox
        self.assertLessEqual(top, 20)
        self.assertGreaterEqual(bottom, 560)


class _FakeWord:
    def __init__(self, name, broken=False):
        self.name = name
        if not broken:
            self.Documents = []

    def __eq__(self, other):
        return self.name == other


class ReusableWordSessionTests(unittest.TestCase):
    def _fake_sessions(self, broken=()):
        log = []

        @contextmanager
        def fake_session(lock_timeout=600.0, visible=False):
            n = len([e for e in log if e[0] == 'open'])
            log.append(('open', n))
            try:
                yield _FakeWord(f'word{n}', broken=n in broken)
            finally:
                log.append(('close', n))
        return log, fake_session

    def test_reuses_then_recycles_after_max_uses(self):
        log, fake = self._fake_sessions()
        with mock.patch.object(word_com, 'word_session', fake):
            with ReusableWordSession(max_uses=2, yield_s=0) as word:
                got = [word.get().name for _ in range(5)]
        self.assertEqual(got, ['word0', 'word0', 'word1', 'word1', 'word2'])
        self.assertEqual(log, [('open', 0), ('close', 0), ('open', 1), ('close', 1),
                               ('open', 2), ('close', 2)])

    def test_close_after_failure_starts_fresh_word(self):
        log, fake = self._fake_sessions()
        with mock.patch.object(word_com, 'word_session', fake):
            word = ReusableWordSession(max_uses=20, yield_s=0)
            self.assertEqual(word.get().name, 'word0')
            word.close()
            self.assertEqual(word.get().name, 'word1')
            word.close()
            word.close()
        self.assertEqual(log, [('open', 0), ('close', 0), ('open', 1), ('close', 1)])

    def test_half_started_word_is_replaced_once(self):
        log, fake = self._fake_sessions(broken={0})
        with mock.patch.object(word_com, 'word_session', fake), \
                mock.patch.object(word_com.time, 'sleep'):
            with ReusableWordSession(yield_s=0) as word:
                self.assertEqual(word.get().name, 'word1')
        self.assertEqual(log, [('open', 0), ('close', 0), ('open', 1), ('close', 1)])

    def test_two_broken_starts_raise(self):
        _log, fake = self._fake_sessions(broken={0, 1})
        with mock.patch.object(word_com, 'word_session', fake), \
                mock.patch.object(word_com.time, 'sleep'):
            with ReusableWordSession(yield_s=0) as word:
                with self.assertRaises(RuntimeError):
                    word.get()

    def test_never_opened_never_closes(self):
        log, fake = self._fake_sessions()
        with mock.patch.object(word_com, 'word_session', fake):
            with ReusableWordSession():
                pass
        self.assertEqual(log, [])


class StripHeaderFooterRefsTests(unittest.TestCase):
    def test_removes_footer_ref_keeps_page_setup_and_body(self):
        from docx import Document
        from docx.shared import Twips

        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, 'src.docx')
            dst = os.path.join(tmp, 'dst.docx')
            doc = Document()
            doc.add_paragraph('Which of the following statements are positive?')
            section = doc.sections[0]
            section.page_width = Twips(11906)
            section.page_height = Twips(16838)
            section.footer.paragraphs[0].text = '166'
            doc.save(src)

            with zipfile.ZipFile(src) as z:
                xml = z.read('word/document.xml').decode('utf-8')
            self.assertIn('footerReference', xml)
            self.assertIn('pgSz', xml)

            strip_docx_header_footer_refs(src, dst)

            with zipfile.ZipFile(dst) as z:
                out = z.read('word/document.xml').decode('utf-8')
            self.assertNotIn('footerReference', out)
            self.assertNotIn('headerReference', out)
            self.assertIn('pgSz', out)
            self.assertIn('11906', out)
            self.assertIn('Which of the following statements are positive?', out)


class RenderDocPngTests(unittest.TestCase):
    """`render_doc_png` stacks every page; Word is replaced by a fake PDF."""

    def _render(self, n_pages, **kw):
        import fitz

        def fake_export(_word, _src, pdf_path):
            pdf = fitz.open()
            for i in range(n_pages):
                page = pdf.new_page(width=595, height=842)
                page.insert_text((72, 100), f'Page {i + 1} line one', fontsize=24)
                page.insert_text((72, 200), f'Page {i + 1} line two', fontsize=24)
            pdf.save(pdf_path)
            pdf.close()
            return None

        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, 'q.docx')
        from docx import Document
        Document().save(src)
        out = os.path.join(tmp, 'out.png')
        with mock.patch.object(word_com, '_require_available'), \
                mock.patch.object(word_com, 'export_to_pdf', fake_export):
            word_com.render_doc_png(None, src, out, width_px=600,
                                    transparent=False, whiteness_threshold=250,
                                    bottom_padding_px=10,
                                    symmetric_horizontal_crop=False,
                                    text_area_crop=False, **kw)
        with Image.open(out) as im:
            return im.size

    def test_pages_are_stacked(self):
        one_w, one_h = self._render(1)
        three_w, three_h = self._render(3)
        self.assertEqual(three_w, one_w)
        self.assertEqual(three_h, 3 * one_h)

    def test_max_pages_limits_the_stack(self):
        _w, one_h = self._render(1)
        _w, h = self._render(3, max_pages=2)
        self.assertEqual(h, 2 * one_h)

    def test_first_page_helper_is_one_page(self):
        with mock.patch.object(word_com, 'render_doc_png') as m:
            word_com.render_first_page_png('word', 'a.docx', 'b.png', width_px=500)
        self.assertEqual(m.call_args.kwargs['max_pages'], 1)


if __name__ == '__main__':
    unittest.main()
