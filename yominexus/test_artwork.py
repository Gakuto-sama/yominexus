import io
import unittest
from unittest.mock import Mock, patch
from PIL import Image
import artwork


def cover(fmt='JPEG', color='red', size=(64,96)):
    file = io.BytesIO()
    Image.new('RGB', size, color).save(file, format=fmt)
    return 'image/'+fmt.lower(),file.getvalue()


class CoverSyncTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.settings = {'jellyfin':{'secret':'test'}, 'komga':{}, 'suwayomi':{}}
        self.data = dict(item='book', kind='Book', path='/manga/Series/Volume 1.cbz',
                         komga='books/b', library='lib', kg_path='/manga/Series/Volume 1.cbz',
                         result={'relative':'Series/Volume 1.cbz'})
        self.item = dict(Path=self.data['path'], Type='Book', ImageTags={'Primary':'abc'})
        self.enterContext(patch.object(artwork,'jellyfin_item',return_value=self.item))
        self.img = cover()
        self.old = artwork.digest(b'original')
        self.new = artwork.digest(self.img[1])

    def sync(self, owned=''):
        return artwork.reconcile(self.api,self.settings,self.data,owned)

    def test_mobile_formats(self):
        for fmt in ('WEBP','AVIF'):
            with self.subTest(fmt=fmt):
                media,content = artwork.portrait(*cover(fmt))
                self.assertEqual(media,'image/jpeg')
                self.assertEqual(Image.open(io.BytesIO(content)).size,(64,96))

    def test_landscape_and_corrupt_data_rejected(self):
        with self.assertRaises(ValueError):
            artwork.portrait(*cover(size=(96,64)))
        with self.assertRaises(OSError):
            artwork.portrait('image/jpeg',b'no image')

    def test_komf_arrives_after_assembly(self):
        self.api.request.side_effect = [
            {'libraryId':'lib','url':self.data['path']},
            [{'type':'USER_UPLOADED','selected':True}], self.img]
        with patch.object(artwork,'current',side_effect=[self.old,self.new]):
            self.assertEqual(self.sync(self.old), ('ready','Komga',self.new))
        self.api.upload_jellyfin_image.assert_called_once()

    def test_inherited_landscape_webtoon(self):
        self.item['Type']='Folder'
        self.data=dict(item='folder',kind='Folder',landscape=True,manga=5,path=self.item['Path'])
        self.api.request.return_value={'Items':[{'Id':'child','ImageTags':{'Primary':'page'}}]}
        self.api.suwayomi_cover.return_value=self.img
        with patch.object(artwork,'current',side_effect=[self.old,self.old,self.new]):
            self.assertEqual(self.sync(),('ready','Suwayomi',self.new))

    def test_manual_change_preserved(self):
        with patch.object(artwork,'current',return_value='manual'):
            self.assertEqual(self.sync(self.old)[0],'protected')
        self.api.upload_jellyfin_image.assert_not_called()

    def test_untracked_custom_cover_preserved(self):
        with patch.dict('os.environ',{'MANGA_PUBLICATION_ROOT':'/unused'}), patch.object(
                artwork,'current',return_value='manual'), patch.object(artwork,'first_page',return_value=self.old):
            self.assertEqual(self.sync()[0],'protected')
        self.api.upload_jellyfin_image.assert_not_called()

    def test_wrong_library_is_rejected(self):
        self.api.request.return_value={'libraryId':'other','url':self.data['path']}
        with patch.object(artwork,'current',return_value=self.old),self.assertRaises(ValueError):
            self.sync(self.old)
        self.api.upload_jellyfin_image.assert_not_called()

    def test_locked_book(self):
        self.item['LockData']=True
        self.assertEqual(self.sync()[0],'protected')
        self.api.upload_jellyfin_image.assert_not_called()

    def test_mangadex_title_alone_cannot_identify_work(self):
        with patch.object(artwork,'indexed_mangadex_id',return_value=''):
            self.assertIsNone(artwork.provider(self.api,self.settings,{'id':'other','name':'Series'},1))
        self.api.request.assert_not_called()

    def test_wrong_komga_link_never_downloads_cover(self):
        with patch.object(artwork,'indexed_mangadex_id',return_value='wrong'), patch.object(
                artwork.work_identity,'matches_mangadex_title',return_value=False):
            self.assertIsNone(artwork.provider(self.api,self.settings,dict(id='b',name='BLAME!'),2))
        self.api.request.assert_not_called()

    def test_generated_komga_thumbnail_receives_verified_cover(self):
        self.data.update(volume='2', result=dict(komga_series='s',komga_book='b'))
        thumbs = [dict(type='GENERATED',selected=True)]
        self.api.request.side_effect = [dict(libraryId='lib',url=self.data['path'],seriesId='s'),
                                        thumbs,dict(id='s',libraryId='lib'),thumbs]
        with patch.object(artwork,'provider',return_value=self.img), patch.object(
                artwork,'current',side_effect=[self.old,self.new]):
            self.assertEqual(self.sync(self.old)[0],'ready')
        self.api.upload_komga_book_image.assert_called_once_with({},'b',*self.img)
    def test_explicit_mangadex_volume_prefers_requested_language(self):
        def entry(locale,volume,name):
            return dict(attributes=dict(locale=locale,volume=volume,fileName=name),
                        relationships=[dict(type='manga',id='verified')])
        self.api.request.side_effect = [
            dict(total=3,data=[entry('ja','1','jp.jpg'),entry('fr','1','fr.jpg'),entry('fr','2','wrong.jpg')]),
            self.img]
        with patch.object(artwork,'indexed_mangadex_id',return_value='verified'), patch.object(
                artwork.work_identity,'matches_mangadex_title',return_value=True):
            self.assertEqual(artwork.provider(self.api,self.settings,{'id':'series','name':'Series'},1),self.img)
        self.assertIn('verified/fr.jpg',self.api.request.call_args.args[1])

    def test_background_backoff_and_explicit_retry(self):
        import sqlite3
        import tempfile
        self.enterContext(patch.dict('os.environ',{'MANGA_PUBLICATION_ROOT':'/unused'}))
        temp=self.enterContext(tempfile.TemporaryDirectory())
        self.api.database=lambda: sqlite3.connect(temp+'/test.db')
        with self.api.database() as db:
            db.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,payload TEXT)')
        self.settings['jellyfin']['url']='http://jf.test'
        self.settings['suwayomi']['url']='http://suwayomi.test'
        self.data['label']='Demo'
        with patch.object(artwork,'targets',return_value=[self.data]), patch.object(
                artwork,'reconcile',return_value=('waiting','','')) as sync, patch.object(
                artwork.time,'time',return_value=1000) as clock:
            artwork.tick(self.api,self.settings)
            clock.return_value=1299
            artwork.tick(self.api,self.settings)
            self.assertEqual(sync.call_count,1)
            clock.return_value=1300
            artwork.tick(self.api,self.settings)
            self.assertEqual(sync.call_count,2)
            self.settings['artwork_sync']=False
            clock.return_value=2500
            artwork.tick(self.api,self.settings)
            self.assertEqual(sync.call_count,2)
            artwork.command(self.api.database,'missing')
            artwork.tick(self.api,self.settings)
            self.assertEqual(sync.call_count,3)
