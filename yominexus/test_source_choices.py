import unittest
from unittest.mock import patch
import app


class SourceChoicesTests(unittest.TestCase):
    def setUp(self):
        self.settings = {'suwayomi': {'url':'http://test'}, 'search_excluded_sources':['2'], 'bridge':True}
        self.sources = [{'id':'1','name':'Included','lang':'fr'},{'id':'2','name':'Excluded','lang':'fr'},
                        {'id':'3','name':'English','lang':'en'}]

    def test_lists_are_available_before_any_scan(self):
        with patch.object(app,'suwayomi_sources',return_value=self.sources), patch.object(app,'scan_search_sources') as scan:
            html = app.source_selection_panel(self.settings,'csrf')
        self.assertIn('Inclus dans la recherche <span>1</span>',html)
        self.assertIn('Exclus de la recherche <span>1</span>',html)
        self.assertIn('Exclure Included',html)
        self.assertIn('Inclure Excluded',html)
        self.assertNotIn('English',html)
        scan.assert_not_called()

    def test_manual_exclusion_is_idempotent_and_preserves_other_settings(self):
        with patch.object(app,'suwayomi_sources',return_value=self.sources):
            changed = app.source_exclusion(self.settings,'1','exclude')
            repeated = app.source_exclusion(changed,'1','exclude')
        self.assertEqual(repeated['search_excluded_sources'],['1','2'])
        self.assertTrue(repeated['bridge'])
        self.assertEqual(self.settings['search_excluded_sources'],['2'])

    def test_reinclude_preserves_other_exclusions_without_scan(self):
        changed = app.source_exclusion(self.settings,'2','include')
        self.assertEqual(changed['search_excluded_sources'],[])

    def test_unknown_or_non_french_source_is_rejected(self):
        with patch.object(app,'suwayomi_sources',return_value=self.sources):
            for key in ['3','999']:
                with self.assertRaises(ValueError):
                    app.source_exclusion(self.settings,key,'exclude')

    def test_offline_source_list_preserves_saved_exclusions(self):
        with patch.object(app,'suwayomi_sources',side_effect=OSError):
            html = app.source_selection_panel(self.settings,'csrf')
        self.assertIn('exclusions enregistrées sont conservées',html)
        self.assertIn('name="source" value="2"',html)


if __name__ == '__main__':
    unittest.main()
