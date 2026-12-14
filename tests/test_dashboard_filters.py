"""Pure unit tests for dashboard filter token parsing and Easy/Advanced mode templates."""
import unittest
from pathlib import Path

from jinja2 import Environment

from app.dashboard import (
    UNTAGGED_SECTION_TOKEN,
    UNTAGGED_TOKEN,
    normalize_sections,
    split_int_filter_tokens,
    split_section_tokens,
)


REPO_ROOT = Path(__file__).parents[1]


class DashboardFilterTokenTests(unittest.TestCase):
    def test_split_int_filter_tokens_handles_ints_untagged_and_noise(self):
        ids, has_null = split_int_filter_tokens(['2023', '2024', 'null', 'bad', '', '2023'])
        self.assertEqual(ids, [2023, 2024])
        self.assertTrue(has_null)

    def test_split_int_filter_tokens_only_untagged(self):
        ids, has_null = split_int_filter_tokens([UNTAGGED_TOKEN])
        self.assertEqual(ids, [])
        self.assertTrue(has_null)

    def test_split_int_filter_tokens_empty_or_none(self):
        self.assertEqual(split_int_filter_tokens(None), ([], False))
        self.assertEqual(split_int_filter_tokens([]), ([], False))
        self.assertEqual(split_int_filter_tokens(['', '   ']), ([], False))

    def test_split_int_filter_tokens_case_insensitive_null(self):
        ids, has_null = split_int_filter_tokens([' NULL ', '12'])
        self.assertEqual(ids, [12])
        self.assertTrue(has_null)

    def test_normalize_sections_keeps_untagged_sentinel_and_drops_all(self):
        self.assertEqual(
            normalize_sections(['A1', 'all', 'ALL', '', '  ', UNTAGGED_SECTION_TOKEN, 'A1', 'B']),
            ['A1', UNTAGGED_SECTION_TOKEN, 'B'],
        )
        self.assertEqual(normalize_sections('all'), [])
        self.assertEqual(normalize_sections('A2'), ['A2'])
        self.assertEqual(normalize_sections(None), [])

    def test_split_section_tokens_separates_untagged_sentinel(self):
        values, has_null = split_section_tokens(['A1', UNTAGGED_SECTION_TOKEN, 'B', 'all'])
        self.assertEqual(values, ['A1', 'B'])
        self.assertTrue(has_null)

    def test_split_section_tokens_only_untagged(self):
        values, has_null = split_section_tokens([UNTAGGED_SECTION_TOKEN])
        self.assertEqual(values, [])
        self.assertTrue(has_null)

    def test_split_section_tokens_no_untagged(self):
        values, has_null = split_section_tokens(['A1', 'A2'])
        self.assertEqual(values, ['A1', 'A2'])
        self.assertFalse(has_null)


class EasyModeAndDashboardTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base_html = (REPO_ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
        cls.dashboard_html = (REPO_ROOT / 'templates' / 'dashboard.html').read_text(encoding='utf-8')
        cls.i18n_js = (REPO_ROOT / 'static' / 'js' / 'i18n.js').read_text(encoding='utf-8')

    def test_templates_have_valid_jinja_syntax(self):
        env = Environment()
        env.parse(self.base_html)
        env.parse(self.dashboard_html)

    def test_base_and_i18n_expose_system_wide_easy_advanced_mode(self):
        self.assertIn("html[data-oqb-ui-mode='easy'] .oqb-advanced-only", self.base_html.replace('"', "'"))
        self.assertIn("html[data-oqb-ui-mode='advanced'] .oqb-easy-only", self.base_html.replace('"', "'"))
        self.assertIn('data-oqb-ui-mode-btn="easy"', self.base_html)
        self.assertIn('data-oqb-ui-mode-btn="advanced"', self.base_html)
        self.assertIn('OQB.setUiMode(', self.base_html)
        self.assertIn('oqb_uiMode', self.i18n_js)
        self.assertIn('oqb:uimode', self.i18n_js)
        self.assertIn('setUiMode', self.i18n_js)

    def test_dashboard_multi_select_filters_use_any_and_select_all(self):
        for prefix in ('year', 'section', 'topic', 'subtopic', 'chapter', 'subchapter'):
            self.assertIn(f'id="{prefix}AnyBtn"', self.dashboard_html)
            self.assertIn(f'id="{prefix}AnyHint"', self.dashboard_html)
        self.assertIn('Any includes untagged questions.', self.dashboard_html)
        self.assertIn('updateMultiFilterDropdownUI', self.dashboard_html)

    def test_dashboard_level_filter_has_any_pill_and_defaults_unselected(self):
        self.assertIn('id="levelAnyBtn"', self.dashboard_html)
        self.assertIn('onclick="clearAllLevels()"', self.dashboard_html)
        # None of the 4 level checkboxes should be pre-checked in the initial markup.
        for level_id in ('level1', 'level2', 'level3', 'levelNull'):
            self.assertIn(f'id="{level_id}"', self.dashboard_html)
            idx = self.dashboard_html.index(f'id="{level_id}"')
            tag_end = self.dashboard_html.index('>', idx)
            self.assertNotIn('checked', self.dashboard_html[idx:tag_end])

    def test_dashboard_sidebar_order_and_easy_mode_controls(self):
        source_pos = self.dashboard_html.index('id="sourceDSE"')
        qtype_pos = self.dashboard_html.index('id="qTypeAll"')
        year_pos = self.dashboard_html.index('id="yearDropdownBtn"')
        self.assertLess(source_pos, qtype_pos)
        self.assertLess(qtype_pos, year_pos)

        self.assertIn('id="hiddenAdvancedFiltersNotice"', self.dashboard_html)
        self.assertIn('clearHiddenAdvancedFilters()', self.dashboard_html)
        self.assertIn('oqb-advanced-only', self.dashboard_html)

    def test_selection_chip_has_show_selected_toggle_and_subject_in_sidebar_header(self):
        self.assertIn('id="selectionChipFilterBtn"', self.dashboard_html)
        self.assertIn('onclick="toggleShowSelectedFromChip()"', self.dashboard_html)
        # Subject select lives inside #filterForm and inside the sidebar card-header.
        form_pos = self.dashboard_html.index('id="filterForm"')
        header_pos = self.dashboard_html.index('class="card-header', form_pos)
        subject_pos = self.dashboard_html.index('id="subjectSelect"')
        body_pos = self.dashboard_html.index('class="card-body"', form_pos)
        self.assertLess(form_pos, header_pos)
        self.assertLess(header_pos, subject_pos)
        self.assertLess(subject_pos, body_pos)

    def test_mobile_part_order_and_clean_reading_view_toggle(self):
        # Mobile-only CSS places part rails above their paper image.
        self.assertIn('.hierarchy-children > .qsheet-row > .qsheet-rail', self.dashboard_html)
        self.assertIn('order: -1;', self.dashboard_html)
        # All-width Clean reading view CSS hides rails & empty placeholder rows.
        self.assertIn('#questionList.clean-reading-view .qsheet-rail', self.dashboard_html)
        self.assertIn('#questionList.clean-reading-view .qsheet-row', self.dashboard_html)
        self.assertIn(':has(> .qsheet-paper--empty)', self.dashboard_html)
        # All-width toolbar toggle button & synced View dropdown switch (no d-md-none).
        self.assertIn('id="cleanReadingViewBtn"', self.dashboard_html)
        self.assertIn('id="cleanReadingViewSwitch"', self.dashboard_html)
        btn_idx = self.dashboard_html.index('id="cleanReadingViewBtn"')
        btn_tag_start = self.dashboard_html.rindex('<button', 0, btn_idx)
        self.assertNotIn('d-md-none', self.dashboard_html[btn_tag_start:btn_idx + 40])
        self.assertIn("CLEAN_READING_VIEW: 'oqb_cleanReadingView'", self.dashboard_html)
        self.assertIn('initCleanReadingView()', self.dashboard_html)
        # Scroll anchor pinning on Clean reading view toggle and page refresh restoration.
        self.assertIn("const READING_ANCHOR_SESSION_KEY = 'oqb_readingAnchor'", self.dashboard_html)
        self.assertIn('captureReadingAnchor()', self.dashboard_html)
        self.assertIn('pinAnchorElement(', self.dashboard_html)
        self.assertIn('maybeRestoreReadingAnchor()', self.dashboard_html)
        self.assertIn('onQuestionListRendered(', self.dashboard_html)

    def test_explain_preview_uses_llm_context_endpoint_and_syncs_slots(self):
        self.assertIn('/explain/preview/${assetType}', self.dashboard_html)
        self.assertIn('/explain/endpoints?version_priority=', self.dashboard_html)
        self.assertIn('payload.slots', self.dashboard_html)
        self.assertIn('Exact content sent to the AI', self.dashboard_html)

    def test_sheet_intrinsic_width_prefers_server_header_over_safari_natural_width(self):
        # iOS Safari can report subsampled physical-pixel naturalWidth (e.g. 955px
        # for a 1940px PNG on a 3x mobile screen). _qsheetIntrinsicWidth must prefer
        # data-natural-width over img.naturalWidth so siblings stay on one scale.
        fn_start = self.dashboard_html.index('function _qsheetIntrinsicWidth(img)')
        fn_end = self.dashboard_html.index('function _qsheetWidthStyle(', fn_start)
        fn_body = self.dashboard_html[fn_start:fn_end]
        dw_pos = fn_body.index('img.dataset.naturalWidth')
        nat_pos = fn_body.index('img.naturalWidth')
        self.assertLess(dw_pos, nat_pos)
        self.assertNotIn('_img_diag', self.dashboard_html)


if __name__ == '__main__':
    unittest.main()
