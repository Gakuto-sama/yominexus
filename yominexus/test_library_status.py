import unittest
from library_status import attach

class LibraryStatusTests(unittest.TestCase):
    def setUp(self):
        self.settings={'jellyfin':{'url':'http://jf'},'suwayomi':{'url':'http://source'}}
        self.account={'Id':'alice'}
        self.item={'id':4,'manga_id':7,'title':'Same title','status':'Téléchargée'}
        self.book={'Id':'book','Type':'Book','IsFolder':False,'ProviderIds':{
            'YomiNexusServer':'http://source','SuwayomiMangaId':'7','YomiNexusChapters':'[1,2]'}}
    def run_attach(self, book, scope):
        def request(service,path,**kwargs):
            self.assertIn('userId=alice',path)
            self.assertEqual(kwargs['jellyfin_token'],'user-token')
            return {'Items':[book]}
        attach([self.item],self.settings,self.account,'user-token',request,{4:scope})
    def test_complete_verified_import_exposes_read_link(self):
        self.run_attach(self.book,[1,2])
        self.assertTrue(self.item['library']['complete'])
        self.assertEqual(self.item['status'],'Disponible dans Jellyfin')
    def test_existing_provider_ids_are_readable(self):
        self.book['ProviderIds'] = dict(MangaManagerServer='http://source',
                                        SuwayomiMangaId='7', MangaManagerChapters='[1,2]')
        self.run_attach(self.book, [1, 2])
        self.assertTrue(self.item['library']['complete'])

    def test_do_not_mix_new_server_and_legacy_chapters(self):
        self.book['ProviderIds'] = dict(YomiNexusServer='http://source', SuwayomiMangaId='7',
                                        MangaManagerServer='http://other', MangaManagerChapters='[1,2]')
        self.run_attach(self.book, [1, 2])
        self.assertFalse(self.item.get('library', {}).get('complete'))

    def test_partial_import_does_not_mark_entire_selection_available(self):
        self.run_attach(self.book,[1,2,3])
        self.assertFalse(self.item['library']['complete'])
        self.assertEqual(self.item['status'],'Téléchargée')
    def test_identical_title_without_provenance_is_not_proof(self):
        self.book['ProviderIds']={}
        self.run_attach(self.book,[1])
        self.assertNotIn('library',self.item)
    def test_other_server_same_numeric_id_is_not_a_match(self):
        self.book['ProviderIds']['YomiNexusServer']='http://different-source'
        self.run_attach(self.book,[1])
        self.assertNotIn('library',self.item)
