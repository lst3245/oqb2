import unittest

from app.utils import parse_format_priority, stored_format_priority


class ParseFormatPriorityTest(unittest.TestCase):
    def test_blank_is_builtin_order(self):
        self.assertEqual(parse_format_priority(None), ['IMG', 'MD', 'DOC'])
        self.assertEqual(parse_format_priority(''), ['IMG', 'MD', 'DOC'])

    def test_supplied_order_first_then_missing(self):
        self.assertEqual(parse_format_priority('md'), ['MD', 'IMG', 'DOC'])
        self.assertEqual(parse_format_priority('DOC, MD'), ['DOC', 'MD', 'IMG'])

    def test_unknown_and_duplicate_tokens_dropped(self):
        self.assertEqual(parse_format_priority('PDF,MD,MD,,IMG'), ['MD', 'IMG', 'DOC'])

    def test_accepts_a_list(self):
        self.assertEqual(parse_format_priority(['doc', 'img']), ['DOC', 'IMG', 'MD'])


class StoredFormatPriorityTest(unittest.TestCase):
    def test_blank_and_builtin_store_null(self):
        self.assertIsNone(stored_format_priority(None))
        self.assertIsNone(stored_format_priority('  '))
        self.assertIsNone(stored_format_priority('IMG,MD,DOC'))
        self.assertIsNone(stored_format_priority('img'))

    def test_other_orders_store_full_list(self):
        self.assertEqual(stored_format_priority('MD'), 'MD,IMG,DOC')
        self.assertEqual(stored_format_priority('DOC,IMG,MD'), 'DOC,IMG,MD')


if __name__ == '__main__':
    unittest.main()
