"""IMG width in generated documents: auto / full / custom scaling (no live DB)."""
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from docx import Document
from docx.shared import Cm, Inches
from flask import Flask
from PIL import Image

from app import generator

_EMU_TOLERANCE = 2000  # python-docx rounds lengths to whole EMUs


class NormalizeImageScaleTests(unittest.TestCase):
    def test_defaults(self):
        expected = {'mode': 'auto', 'pct': 85, 'scale_answers': False}
        self.assertEqual(generator._normalize_image_scale(), expected)
        self.assertEqual(generator._normalize_image_scale({}), expected)
        self.assertEqual(generator._normalize_image_scale(form={}), expected)
        self.assertEqual(generator._normalize_image_scale('bogus'), expected)

    def test_unknown_mode_falls_back_to_auto(self):
        self.assertEqual(generator._normalize_image_scale({'mode': 'huge'})['mode'], 'auto')
        self.assertEqual(generator._normalize_image_scale({'mode': ' FULL '})['mode'], 'full')

    def test_percent_is_clamped(self):
        pct = lambda raw: generator._normalize_image_scale({'mode': 'custom', 'pct': raw})['pct']
        self.assertEqual(pct(5), 10)
        self.assertEqual(pct(250), 100)
        self.assertEqual(pct('70'), 70)
        self.assertEqual(pct('72.6'), 72)
        self.assertEqual(pct('abc'), 85)

    def test_form_keys(self):
        scale = generator._normalize_image_scale(form={
            'image_scale_mode': 'custom', 'image_scale_pct': '60',
            'image_scale_answers': 'on',
        })
        self.assertEqual(scale, {'mode': 'custom', 'pct': 60, 'scale_answers': True})
        # An unchecked checkbox is simply absent from the form.
        scale = generator._normalize_image_scale(form={'image_scale_mode': 'full'})
        self.assertFalse(scale['scale_answers'])

    def test_saved_generation_options_keys(self):
        scale = generator._normalize_image_scale({
            'image_scale_mode': 'full', 'image_scale_pct': 90,
            'image_scale_answers': True,
        })
        self.assertEqual(scale, {'mode': 'full', 'pct': 90, 'scale_answers': True})

    def test_normalized_dict_passes_through(self):
        raw = {'mode': 'custom', 'pct': 40, 'scale_answers': True}
        self.assertEqual(generator._normalize_image_scale(raw), raw)


class ComputeImageWidthTests(unittest.TestCase):
    def assertLengthEqual(self, actual, expected):
        self.assertAlmostEqual(int(actual), int(expected), delta=_EMU_TOLERANCE)

    def test_auto_keeps_96_dpi_size(self):
        width = generator._compute_image_width(480, 200, 'QUE')
        self.assertLengthEqual(width, Inches(5.0))

    def test_auto_caps_wide_images_at_six_inches(self):
        width = generator._compute_image_width(2000, 300, 'QUE', {'mode': 'auto'})
        self.assertLengthEqual(width, Inches(6.0))

    def test_full_uses_printable_width(self):
        width = generator._compute_image_width(300, 100, 'QUE', {'mode': 'full'})
        self.assertLengthEqual(width, Cm(generator.PRINTABLE_WIDTH_CM))

    def test_custom_uses_share_of_printable_width(self):
        width = generator._compute_image_width(
            300, 100, 'QUE', {'mode': 'custom', 'pct': 50})
        self.assertLengthEqual(width, Cm(generator.PRINTABLE_WIDTH_CM / 2))

    def test_answers_keep_auto_unless_asked(self):
        for atype in ('ANS', 'SOL'):
            width = generator._compute_image_width(96, 96, atype, {'mode': 'full'})
            self.assertLengthEqual(width, Inches(1.0))
            width = generator._compute_image_width(
                96, 96, atype, {'mode': 'full', 'scale_answers': True})
            self.assertLengthEqual(width, Cm(generator.PRINTABLE_WIDTH_CM))

    def test_tall_image_is_shrunk_to_fit_one_page(self):
        # 1:4 aspect ratio: full width would be 73.84 cm tall.
        width = generator._compute_image_width(100, 400, 'QUE', {'mode': 'full'})
        self.assertLengthEqual(width, Cm(generator.PRINTABLE_HEIGHT_CM / 4))
        height_cm = int(width) / int(Cm(1)) * 4
        self.assertLessEqual(height_cm, generator.PRINTABLE_HEIGHT_CM + 0.01)


class AddPictureTests(unittest.TestCase):
    def _render(self, image_scale, asset_type='QUE', size=(300, 100)):
        with tempfile.TemporaryDirectory() as tmp:
            Image.new('RGB', size, 'white').save(os.path.join(tmp, 'q.png'))
            asset = SimpleNamespace(file_path='q.png', file_format='IMG', version='EN',
                                    part_number=1)
            fake_assets = SimpleNamespace(query=SimpleNamespace(
                filter_by=lambda **_kw: SimpleNamespace(all=lambda: [asset])))
            question = SimpleNamespace(id=1, qid='Q1', answer='', correct_percentage=None)
            doc = Document()
            generator._define_oqb_styles(doc)
            with patch.object(generator, 'QuestionAsset', fake_assets):
                generator.add_question_content_to_doc(
                    doc, question, asset_type, False, tmp, image_scale=image_scale)
            return doc.inline_shapes[0].width

    def test_picture_width_follows_mode(self):
        self.assertAlmostEqual(int(self._render(None)), int(Inches(300 / 96)),
                               delta=_EMU_TOLERANCE)
        self.assertAlmostEqual(int(self._render({'mode': 'full'})),
                               int(Cm(generator.PRINTABLE_WIDTH_CM)), delta=_EMU_TOLERANCE)
        self.assertAlmostEqual(int(self._render({'mode': 'custom', 'pct': 80})),
                               int(Cm(generator.PRINTABLE_WIDTH_CM * 0.8)), delta=_EMU_TOLERANCE)

    def test_answer_picture_stays_original_by_default(self):
        self.assertAlmostEqual(int(self._render({'mode': 'full'}, asset_type='ANS')),
                               int(Inches(300 / 96)), delta=_EMU_TOLERANCE)


class CreateWordDocumentPassesScaleTests(unittest.TestCase):
    def test_every_content_call_gets_the_scale(self):
        seen = []

        def fake_add(doc, question, asset_type, *_args, **kwargs):
            seen.append((asset_type, kwargs.get('image_scale')))

        question = SimpleNamespace(id=5, qid='Q1', q_type='CQ', answer='', parent=None)
        spacing = {k: {'before_mode': 'lines', 'before_lines': 0,
                       'after_mode': 'lines', 'after_lines': 0} for k in ('mc', 'cq')}
        app = Flask(__name__)
        app.config['SOURCE_PATH'] = '.'
        with app.app_context(), patch.object(
            generator, 'add_question_content_to_doc', side_effect=fake_add
        ), patch.object(generator, '_question_has_content', return_value=True):
            generator.create_word_document(
                [question], {'placement': 'inline', 'mc': 'ANS', 'cq': 'ANS', 'fallback': False},
                spacing, show_qid=True, show_qid_answer=True,
                image_scale={'image_scale_mode': 'full'},
            )
        expected = {'mode': 'full', 'pct': 85, 'scale_answers': False}
        self.assertEqual(seen, [('QUE', expected), ('ANS', expected)])


if __name__ == '__main__':
    unittest.main()
