"""Regression checks for the generation-options page structure."""
import re
import unittest
from pathlib import Path

from jinja2 import Environment


TEMPLATE_PATH = Path(__file__).parents[1] / 'templates' / 'generate.html'


class GenerationOptionsTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = TEMPLATE_PATH.read_text(encoding='utf-8')

    def test_template_has_valid_jinja_syntax(self):
        Environment().parse(self.template)

    def test_sequential_numbering_is_default_and_follows_compact_keys(self):
        sequential = re.search(
            r'id="showSeqNo"[^>]*name="show_seq_no"[^>]*checked',
            self.template,
        )
        self.assertIsNotNone(sequential)
        answers = self.template.index('id="answerPlacement"')
        compact = self.template.index('id="compactMcAnswerKeyPanel"')
        numbering = self.template.index('id="showSeqNo"')
        self.assertLess(answers, compact)
        self.assertLess(compact, numbering)
        self.assertIn(
            'Turn on sequential numbering below to add them.',
            self.template,
        )

    def test_compact_numbering_is_hidden_instead_of_disabled(self):
        self.assertIn('id="mcKeyNumberingOptions"', self.template)
        self.assertIn('id="mcKeyNumberingHint"', self.template)
        self.assertNotIn(
            "document.getElementById('mcKeyIncludeSeq').disabled",
            self.template,
        )
        self.assertNotIn(
            "document.getElementById('mcKeyRangeTitle').disabled",
            self.template,
        )

    def test_advanced_sections_and_summaries_exist(self):
        for element_id in (
            'assetOptionsCollapse',
            'assetOptionsSummary',
            'structureOptionsCollapse',
            'structureOptionsSummary',
            'spacingOptionsCollapse',
            'spacingOptionsSummary',
        ):
            self.assertIn(f'id="{element_id}"', self.template)
        self.assertIn('syncAdvancedOptionSummaries({openCustomized: true})',
                      self.template)

    def test_answer_mode_changes_do_not_overwrite_qid_choice(self):
        self.assertNotIn('showQidAnswerCheckbox.checked', self.template)
        self.assertIn('id="applySpacingToAnsDiv"', self.template)

    def test_per_type_answer_controls_exist(self):
        for element_id, name in (
            ('answerPlacement', 'answer_placement'),
            ('answerTypeMc', 'answer_type_mc'),
            ('answerTypeCq', 'answer_type_cq'),
            ('answerFallback', 'answer_fallback'),
        ):
            self.assertRegex(self.template, rf'id="{element_id}"[^>]*name="{name}"|name="{name}"[^>]*id="{element_id}"')
        self.assertRegex(self.template, r'id="answerFallback"[^>]*checked')
        self.assertIn('id="answerTypeMcKey"', self.template)
        self.assertNotIn('name="answer_mode"', self.template)
        self.assertNotIn('id="compactMcAnswers"', self.template)

    def test_marks_spacing_mode_controls_exist(self):
        for name, el_id in (('mc_before_mode', 'mcBeforeMarks'), ('mc_after_mode', 'mcAfterMarks'),
                            ('cq_before_mode', 'cqBeforeMarks'), ('cq_after_mode', 'cqAfterMarks')):
            self.assertRegex(self.template, rf'name="{name}" id="{el_id}" value="marks"')
        self.assertIn('id="marksRulesModal"', self.template)
        self.assertIn("restoreSpacingMode('cqAfter', opts.cq_after_mode)", self.template)

    def test_marks_rules_per_paper_override(self):
        self.assertIn('id="marksRulesApply"', self.template)
        self.assertIn("url_for('generator.check_marks_rules')", self.template)
        self.assertIn("formData.set('marks_rules_override'", self.template)
        self.assertIn('savedGenerationOptions.marks_rules_override', self.template)
        self.assertNotIn('View marks rules', self.template)
        self.assertIn('marks-after-per', self.template)
        self.assertIn('<option value="question">', self.template)

    def test_answer_line_style_controls_exist(self):
        for name, el_id in (('mc_after_style', 'mcAfterStyle'), ('cq_after_style', 'cqAfterStyle')):
            self.assertIn(f'name="{name}" id="{el_id}"', self.template)
            self.assertIn(f"{name}: document.getElementById('{el_id}')", self.template)
        self.assertIn('<option value="ruled">{{ t(\'Answer lines\') }}</option>', self.template)

    def test_image_scale_controls_exist(self):
        self.assertIn('id="imageScaleMode" name="image_scale_mode"', self.template)
        for value in ('auto', 'full', 'custom'):
            self.assertIn(f'<option value="{value}"', self.template)
        self.assertIn('id="imageScalePct" name="image_scale_pct"', self.template)
        self.assertIn('id="imageScaleAnswers" name="image_scale_answers"', self.template)
        self.assertIn("image_scale_mode: document.getElementById('imageScaleMode')", self.template)
        self.assertIn('image_scale_pct: readImageScalePct()', self.template)
        self.assertIn("image_scale_answers: getCheckedValue('imageScaleAnswers')", self.template)
        self.assertIn('opts.image_scale_mode', self.template)
        self.assertIn('opts.image_scale_answers', self.template)
        # The custom-width row hides via a plain wrapper: d-flex would beat display:none.
        self.assertIn('<div id="imageScaleCustomWrap" style="display:none;">', self.template)

    def test_hierarchy_mode_control_exists(self):
        self.assertIn('id="hierarchyMode"', self.template)
        self.assertIn('name="hierarchy_mode"', self.template)
        self.assertIn('value="selected"', self.template)
        self.assertIn('value="whole"', self.template)

    def test_remove_question_asks_before_dropping_the_row(self):
        self.assertIn('class="btn btn-sm btn-outline-danger gen-remove-btn"', self.template)
        self.assertIn('onclick="removeSelectedQuestion(this)"', self.template)
        self.assertIn('id="removeQuestionModal"', self.template)
        self.assertIn('onclick="confirmRemoveSelectedQuestion()"', self.template)
        self.assertIn(
            "Remove {qid} from this paper? The question stays in the question bank.",
            self.template,
        )
        self.assertIn('generator.update_selection', self.template)
        confirm = self.template.index('function confirmRemoveSelectedQuestion()')
        drop = self.template.index('item.remove();', confirm)
        self.assertLess(confirm, drop)
        self.assertLess(self.template.index('removeQuestionModal', confirm), drop)

    def test_easy_and_advanced_mode_hooks_and_indicator(self):
        self.assertIn('id="advancedOptionsSection" class="oqb-advanced-only"', self.template)
        self.assertIn('id="compactMcEasyHint"', self.template)
        self.assertIn('id="hiddenAdvancedGenNotice"', self.template)
        self.assertIn('onclick="showAdvancedGenOptions()"', self.template)
        self.assertIn("window.addEventListener('oqb:uimode'", self.template)
        self.assertIn('class="card mb-3 border-primary oqb-advanced-only" id="compactMcAnswerKeyPanel"', self.template)


class NarrowQuestionIdsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.generator import narrow_question_ids
        cls.narrow = staticmethod(narrow_question_ids)

    def test_keeps_posted_order_and_drops_unknown_ids(self):
        self.assertEqual(self.narrow(['1', '2', '3'], ['3', '9', '1', '1']), ['3', '1'])

    def test_matches_ints_and_strips_blanks(self):
        self.assertEqual(self.narrow([1, 2], [' 2 ', '', '2']), ['2'])

    def test_empty_request_clears_the_list(self):
        self.assertEqual(self.narrow(['4', '5'], []), [])
        self.assertEqual(self.narrow(None, ['1']), [])


class FilterAllowedQuestionIdsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.generator import filter_allowed_question_ids
        cls.filter_ids = staticmethod(filter_allowed_question_ids)

    def test_preserves_manual_order_when_query_returns_pk_order(self):
        from types import SimpleNamespace
        # Simulates MariaDB returning WHERE id IN (...) in ascending PK order
        # while the user manually rearranged the paper.
        db_rows = [
            SimpleNamespace(id=7637, subject='ECON'),
            SimpleNamespace(id=7698, subject='ECON'),
            SimpleNamespace(id=8520, subject='ECON'),
            SimpleNamespace(id=13924, subject='ECON'),
        ]
        posted = ['13924', '7698', '8520', '7637']
        kept = self.filter_ids(posted, db_rows, lambda q: q.subject == 'ECON')
        self.assertEqual(kept, ['13924', '7698', '8520', '7637'])

    def test_drops_disallowed_and_unknown_ids_preserving_order_and_deduping(self):
        from types import SimpleNamespace
        db_rows = [
            SimpleNamespace(id=10, subject='ECON'),
            SimpleNamespace(id=20, subject='ICT'),
            SimpleNamespace(id=30, subject='ECON'),
        ]
        posted = ['30', '20', '999', ' 10 ', '', '30']
        kept = self.filter_ids(posted, db_rows, lambda q: q.subject == 'ECON')
        self.assertEqual(kept, ['30', '10'])

    def test_empty_inputs(self):
        self.assertEqual(self.filter_ids([], [], lambda q: True), [])
        self.assertEqual(self.filter_ids(None, [], lambda q: True), [])


if __name__ == '__main__':
    unittest.main()
