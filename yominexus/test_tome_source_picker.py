import unittest
from unittest.mock import Mock
from volume_automation import source_picker


class TomeSourcePickerTests(unittest.TestCase):
    def test_closed_picker_does_not_contact_sources(self):
        manager, search = Mock(), Mock()
        html = source_picker(manager, {'id':7,'title':'Frieren'}, {}, search)
        self.assertIn('Choisir une autre source', html)
        search.assert_not_called()
        manager.inspect.assert_not_called()

    def test_search_keeps_series_and_tome_context(self):
        html = source_picker(Mock(), {'id':7,'title':'Frieren'}, {'choose_source':'1'},
            Mock(return_value=([({'id':123,'title':'Frieren'},'Autre source')], 1, 0)))
        self.assertIn('source_manga=123',html)
        self.assertIn('panel=tomes',html)
        self.assertIn('request_id=7',html)
        self.assertIn('Autres sources',html)

    def test_inspection_groups_hints_without_downloading(self):
        manager = Mock()
        manager.inspect.return_value = {'title':'Frieren','source':'Autre source','chapters':[
            {'name':'Tome 1 Chapitre 1','chapterNumber':1},
            {'name':'Tome 1 Chapitre 2','chapterNumber':2}]}
        html = source_picker(manager, {'id':7,'title':'Frieren'}, {'choose_source':'1','source_manga':'123'}, Mock())
        self.assertIn('Tome 1',html)
        self.assertIn('Chapitres indiqués : 1–2',html)
        self.assertIn('Utiliser ce découpage pour les tomes', html)
        manager.inspect.assert_called_once_with(123,local=True)
        manager.submit.assert_not_called()

    def test_selected_contents_stay_unapproved_and_keep_existing_file_provenance(self):
        from unittest.mock import patch
        import volume_automation as auto
        from test_volume_automation import AutomationPrototypeTests
        fixture = AutomationPrototypeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        manager = fixture.manager
        info = {'id':123,'title':'Manga','source':'Alternative','chapters':[
            {'name':'Tome 1 Chapitre 1','chapterNumber':1},
            {'name':'Tome 1 Chapitre 2','chapterNumber':2}]}
        with patch.object(manager,'inspect',return_value=info), patch.object(auto,'inventory',return_value=(fixture.sources,fixture.entries,fixture.chosen,[])), patch.object(auto,'external_contents',side_effect=AssertionError('selected contents must be retained')):
            plan = auto.use_source(manager, fixture.item, 123, 'yes')
            row = plan['volumes'][0]
            self.assertEqual(row['chapters'],['1','2'])
            self.assertEqual(row['missing'],[])
            self.assertEqual([u['manga_id'] for u in row['units']],[7,8])
            self.assertFalse(row['approved'])
            self.assertFalse(row['auto_ready'])
            again = auto.prepare(manager,fixture.item,force=True)
            self.assertEqual(again['reference']['id'],'suwayomi:123')
