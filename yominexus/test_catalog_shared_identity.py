import unittest
from unittest.mock import patch
import test_volume_automation as fixtures
import volume_automation as auto


class SharedIdentityTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.AutomationPrototypeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.m=self.f.manager
        self.m.settings.update(assembly={'komga_library':'library'},komga={'url':'http://komga.test'})
        self.ref='b0b721ff-c388-4486-aa0f-c2b0bb321512'

    def entry(self,id,ref=None,anilist='123'):
        links=[{'url':'https://anilist.co/manga/'+anilist}]
        if ref is not False:links.append({'url':'https://mangadex.org/title/'+(ref or self.ref)})
        return {'id':id,'libraryId':'library','metadata':{'title':self.f.item['title'],'links':links}}

    def test_chapter_and_tome_catalogues_with_same_ids_resolve_without_target_selection(self):
        with patch.object(self.m,'request',return_value={'content':[self.entry('chapters'),self.entry('tomes')]}):
            identity=auto.catalog_identity(self.m,self.f.item)
        self.assertEqual(identity['mangadex'],self.ref)
        self.assertIsNone(identity['series_id'])
        self.assertEqual(identity['series_ids'],['chapters','tomes'])

    def test_unrelated_or_unidentified_duplicates_still_block(self):
        variants=[self.entry('other',ref=False),self.entry('other',ref='5d1fc77e-706a-4fc5-bea8-486c9be0145d'),self.entry('other',anilist='999')]
        for other in variants:
            with self.subTest(other=other),patch.object(self.m,'request',return_value={'content':[self.entry('a'),other]}):
                with self.assertRaises(ValueError):auto.catalog_identity(self.m,self.f.item)
