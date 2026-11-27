"""Pure unit tests for app.source_pdf (no create_app, no DB)."""
import os
import tempfile
import unittest

import fitz

from app import source_pdf


def _touch(root: str, *parts: str) -> str:
    full = os.path.join(root, *parts)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, 'wb') as fh:
        fh.write(b'%PDF-1.4\n%%EOF\n')
    return full


def _build_synthetic_pdf(path: str, *, target_page: int = 2) -> str:
    """Create a 3-page PDF with distinct geometric layouts on every page.

    Draws the unique target block on 1-based ``target_page`` and returns a PNG
    crop of that block saved beside the PDF.
    """
    doc = fitz.open()
    for pno in (1, 2, 3):
        page = doc.new_page(width=595, height=842)
        # Header line common to all pages
        page.draw_line((40, 40), (555, 40), color=(0, 0, 0), width=1)
        if pno == target_page:
            # Distinct question block: framed box + nested shapes + text
            page.draw_rect(fitz.Rect(70, 180, 520, 340), color=(0, 0, 0), width=2)
            page.draw_circle((140, 260), 38, color=(0, 0, 0), width=2)
            page.draw_line((190, 210), (480, 210), color=(0, 0, 0), width=2)
            page.draw_line((190, 245), (420, 245), color=(0, 0, 0), width=2)
            page.draw_line((190, 280), (495, 320), color=(0, 0, 0), width=2)
            page.draw_rect(fitz.Rect(340, 250, 470, 315), color=(0, 0, 0), width=2)
        elif pno == 1:
            # Different pattern on page 1
            for y in range(120, 700, 90):
                page.draw_line((80, y), (500, y), color=(0, 0, 0), width=1.5)
        else:
            # Different pattern on the remaining page
            for x in range(100, 500, 70):
                page.draw_rect(fitz.Rect(x, 420, x + 40, 620), color=(0, 0, 0), width=1.5)
    doc.save(path)

    # Render target_page and crop the question block out as a PNG scan
    crop_path = os.path.join(os.path.dirname(path), f'crop_p{target_page}.png')
    page = doc[target_page - 1]
    clip = fitz.Rect(65, 175, 525, 345)
    pix = page.get_pixmap(dpi=150, clip=clip, colorspace=fitz.csGRAY, alpha=False)
    pix.save(crop_path)
    doc.close()
    return crop_path


class SourcePdfPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.shared = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_section_split_preferred_over_whole_paper(self):
        _touch(self.shared, 'MATC', 'DSE MATC EN', '2024', '2024_P1.pdf')
        _touch(self.shared, 'MATC', 'DSE MATC EN', '2024', '2024_P1A.pdf')
        m = source_pdf.resolve_source_pdf(
            'MATC', 'DSE', 2024, 'P1', section='1A1', version='ENO',
            shared_root=self.shared,
        )
        self.assertIsNotNone(m)
        self.assertEqual(m.lang, 'EN')
        self.assertEqual(m.rel_path, 'DSE MATC EN/2024/2024_P1A.pdf')

    def test_econ_whole_paper_fallback_when_section_split_missing(self):
        _touch(self.shared, 'ECON', 'DSE ECON EN', '2024', '2024_P2.pdf')
        m = source_pdf.resolve_source_pdf(
            'ECON', 'DSE', 2024, 'P2', section='2A', version='EN',
            shared_root=self.shared,
        )
        self.assertIsNotNone(m)
        self.assertEqual(m.rel_path, 'DSE ECON EN/2024/2024_P2.pdf')

    def test_phys_paper_letter_falls_back_to_whole_paper(self):
        _touch(self.shared, 'PHYS', 'DSE PHYS EN', '2024', '2024_P2.pdf')
        m = source_pdf.resolve_source_pdf(
            'PHYS', 'DSE', 2024, 'P2A', section='P2A', version='EN',
            shared_root=self.shared,
        )
        self.assertIsNotNone(m)
        self.assertEqual(m.rel_path, 'DSE PHYS EN/2024/2024_P2.pdf')

    def test_sample_and_practice_papers_ignore_stored_year(self):
        _touch(self.shared, 'CHEM', 'DSE CHEM EN', 'SP', 'SP_P1A.pdf')
        _touch(self.shared, 'CHEM', 'DSE CHEM EN', 'PP', 'PP_P1B.pdf')
        _touch(self.shared, 'MAT1', 'DSE MAT1 EN', 'SP', 'SP_P1A.pdf')
        _touch(self.shared, 'MAT1', 'DSE MAT1 EN', 'PP', 'PP_P1.pdf')

        m_psp = source_pdf.resolve_source_pdf(
            'CHEM', 'DSE', 2012, 'PSP1A', section='1A1', version='EN',
            shared_root=self.shared,
        )
        self.assertEqual(m_psp.rel_path, 'DSE CHEM EN/SP/SP_P1A.pdf')

        m_pp = source_pdf.resolve_source_pdf(
            'CHEM', 'DSE', 2012, 'PP1B', section='1B1', version='EN',
            shared_root=self.shared,
        )
        self.assertEqual(m_pp.rel_path, 'DSE CHEM EN/PP/PP_P1B.pdf')

        m_sp1 = source_pdf.resolve_source_pdf(
            'MAT1', 'DSE', 2012, 'SP1', section='A', version='EN',
            shared_root=self.shared,
        )
        self.assertEqual(m_sp1.rel_path, 'DSE MAT1 EN/SP/SP_P1A.pdf')

        m_pp1 = source_pdf.resolve_source_pdf(
            'MAT1', 'DSE', 2012, 'PP1', section='B', version='EN',
            shared_root=self.shared,
        )
        self.assertEqual(m_pp1.rel_path, 'DSE MAT1 EN/PP/PP_P1.pdf')

    def test_language_preference_and_fallback(self):
        _touch(self.shared, 'MATC', 'DSE MATC EN', '2024', '2024_P1A.pdf')
        _touch(self.shared, 'MATC', 'DSE MATC CH', '2024', '2024_P1A.pdf')
        m_ch = source_pdf.resolve_source_pdf(
            'MATC', 'DSE', 2024, 'P1', section='1A1', version='CHO',
            shared_root=self.shared,
        )
        self.assertEqual(m_ch.lang, 'CH')
        self.assertEqual(m_ch.rel_path, 'DSE MATC CH/2024/2024_P1A.pdf')

        # Missing CH falls back to EN
        _touch(self.shared, 'MATC', 'DSE MATC EN', '2025', '2025_P1B.pdf')
        m_fb = source_pdf.resolve_source_pdf(
            'MATC', 'DSE', 2025, 'P1', section='1B', version='CH',
            shared_root=self.shared,
        )
        self.assertIsNotNone(m_fb)
        self.assertEqual(m_fb.lang, 'EN')
        self.assertEqual(m_fb.rel_path, 'DSE MATC EN/2025/2025_P1B.pdf')

    def test_non_dse_and_marking_schemes_never_chosen(self):
        # Only MS and PER exist in the folder
        _touch(self.shared, 'MATC', 'DSE MATC EN', '2024', '2024_P1_MS.pdf')
        _touch(self.shared, 'MATC', 'DSE MATC EN', '2024', '2024_PER.pdf')
        # Unrelated folder layout is ignored
        _touch(self.shared, 'MATMP', 'RandomFolder', '2026_P1.pdf')

        self.assertIsNone(source_pdf.resolve_source_pdf(
            'MATC', 'DSE', 2024, 'P1', version='EN', shared_root=self.shared,
        ))
        self.assertIsNone(source_pdf.resolve_source_pdf(
            'MATMP', 'DSE', 2026, 'P1', version='EN', shared_root=self.shared,
        ))
        self.assertIsNone(source_pdf.resolve_source_pdf(
            'MAT2', 'CE', 1999, 'P1', version='EN', shared_root=self.shared,
        ))
        self.assertIsNone(source_pdf.resolve_source_pdf(
            'MATC', 'QB', None, None, version='EN', shared_root=self.shared,
        ))
        # Path-traversal subject rejected
        self.assertIsNone(source_pdf.resolve_source_pdf(
            '../MATC', 'DSE', 2024, 'P1', version='EN', shared_root=self.shared,
        ))

    def test_ict_hkdse_from_tic_fallback(self):
        # 2020: whole Paper 1 + Paper 2A + marking (excluded)
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2020 DSE', '2020_HKDSE_ICT_Paper_1.pdf')
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2020 DSE', '2020_HKDSE_ICT_Paper_2A.pdf')
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2020 DSE', '2020_HKDSE_ICT_Paper_1&2A_Marking.pdf')
        # 2024: exact 1B Question-Answer Book + combined P1P2 + marking
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2024 DSE',
               '2024 DSE_Information & Communication Technology Paper 1 Section B (Question-Answer Book)_Restricted.pdf')
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2024 DSE', 'DSE2024P1P2.pdf')
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2024 DSE', 'DSE2024P1P2 marking.pdf')
        # 2025: EN + CH Section B only
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2025 DSE',
               '2025 HKDSE_Information & Communication Technology Paper 1 Section B (Question-Answer Book)_Restricted.pdf')
        _touch(self.shared, 'ICT', 'HKDSE from TIC', '2025 DSE',
               '2025 HKDSE_資訊及通訊科技  試卷一乙部 (試題答題簿)_Restricted.pdf')

        m_2020_1a = source_pdf.resolve_source_pdf(
            'ICT', 'DSE', 2020, 'P1A', version='ENO', shared_root=self.shared,
        )
        self.assertEqual(m_2020_1a.rel_path, 'HKDSE from TIC/2020 DSE/2020_HKDSE_ICT_Paper_1.pdf')

        m_2020_2b = source_pdf.resolve_source_pdf(
            'ICT', 'DSE', 2020, 'P2B', version='ENO', shared_root=self.shared,
        )
        self.assertIsNone(m_2020_2b)

        m_2024_1b = source_pdf.resolve_source_pdf(
            'ICT', 'DSE', 2024, 'P1B', version='ENO', shared_root=self.shared,
        )
        self.assertIn('Paper 1 Section B', m_2024_1b.rel_path)

        m_2024_1a = source_pdf.resolve_source_pdf(
            'ICT', 'DSE', 2024, 'P1A', version='ENO', shared_root=self.shared,
        )
        self.assertEqual(m_2024_1a.rel_path, 'HKDSE from TIC/2024 DSE/DSE2024P1P2.pdf')

        m_2025_ch = source_pdf.resolve_source_pdf(
            'ICT', 'DSE', 2025, 'P1B', version='CHO', shared_root=self.shared,
        )
        self.assertEqual(m_2025_ch.lang, 'CH')
        self.assertIn('試卷一乙部', m_2025_ch.rel_path)

        m_2025_en = source_pdf.resolve_source_pdf(
            'ICT', 'DSE', 2025, 'P1B', version='ENO', shared_root=self.shared,
        )
        self.assertEqual(m_2025_en.lang, 'EN')
        self.assertIn('Paper 1 Section B', m_2025_en.rel_path)


class PagePickTests(unittest.TestCase):
    def test_clear_winner_selected(self):
        scores = [(0.31, 1), (0.78, 6), (0.42, 7)]
        self.assertEqual(source_pdf.pick_winning_page(scores), 6)

    def test_close_pair_returns_none(self):
        scores = [(0.55, 2), (0.52, 5), (0.30, 1)]
        self.assertIsNone(source_pdf.pick_winning_page(scores))

    def test_low_score_returns_none(self):
        scores = [(0.24, 3), (0.10, 1)]
        self.assertIsNone(source_pdf.pick_winning_page(scores))

    def test_single_page_always_wins(self):
        self.assertEqual(source_pdf.pick_winning_page([(0.10, 1)]), 1)


class MatcherAndCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_synthetic_pdf_finds_target_page_and_caches(self):
        pdf_path = os.path.join(self.root, '2024_P1A.pdf')
        crop_path = _build_synthetic_pdf(pdf_path, target_page=2)

        found = source_pdf.find_question_page(pdf_path, [crop_path])
        self.assertEqual(found, 2)

        sys_root = os.path.join(self.root, 'System')
        match = source_pdf.SourcePdfMatch(
            lang='EN', rel_path='DSE MATC EN/2024/2024_P1A.pdf', abs_path=pdf_path,
        )
        page1 = source_pdf.resolve_question_page(42, match, [crop_path], system_root=sys_root)
        self.assertEqual(page1, 2)

        cache_files = os.listdir(source_pdf.cache_dir(sys_root))
        self.assertEqual(len(cache_files), 1)

        # Second call hits cache
        page2 = source_pdf.resolve_question_page(42, match, [crop_path], system_root=sys_root)
        self.assertEqual(page2, 2)

        # Rebuilding the PDF with the block shifted to page 3 invalidates the cache
        _build_synthetic_pdf(pdf_path, target_page=3)
        st = os.stat(pdf_path)
        os.utime(pdf_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        page3 = source_pdf.resolve_question_page(42, match, [crop_path], system_root=sys_root)
        self.assertEqual(page3, 3)


if __name__ == '__main__':
    unittest.main()
