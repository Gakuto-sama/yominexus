import unittest
from unittest.mock import patch, Mock
import app


class SeriesArtworkTests(unittest.TestCase):
    def test_avif_upload_keeps_provider_bytes(self):
        raw=b'avif-provider-image'
        with patch.object(app.CLIENT,'open') as client:
            app.upload_komga_series_image({'url':'http://komga','mode':'key','secret':'test'},'series','image/avif',raw)
        request=client.call_args.args[0]
        self.assertIn(b'filename="series.avif"',request.data)
        self.assertIn(b'Content-Type: image/avif',request.data)
        self.assertIn(raw,request.data)

    def check(self, existing_komga=False, existing_jellyfin=False, indexed=True):
        settings={'assembly':{'komga_library':'kg','jellyfin_library':'jf'},'komga':{},'suwayomi':{},'jellyfin':{'secret':'test'}}
        def request(service,path,*args,**kwargs):
            if path.startswith('api/v1/series?'):
                return {'content':[{'id':'series','libraryId':'kg','url':'/books/Manga'}] if indexed else []}
            if path.endswith('/thumbnails'):
                return [{'type':'USER_UPLOADED','selected':True}] if existing_komga else []
            if kwargs.get('image'):
                return 'image/jpeg',b'existing-series-image'
            return {'Items':[{'Id':'folder','Path':'/media/Manga','ImageTags':{'Primary':'existing'} if existing_jellyfin else {}}]}
        with patch.object(app,'request',side_effect=request), patch.object(app,'suwayomi_cover',return_value=('image/jpeg',b'provider-cover')) as source, patch.object(app,'upload_komga_series_image') as kg, patch.object(app,'upload_jellyfin_image') as jf:
            result=app.ensure_series_artwork(settings,1,'Manga')
        return result,source,kg,jf

    def test_new_series_gets_provider_cover_in_both_services(self):
        result,source,kg,jf=self.check()
        self.assertTrue(result[0]);source.assert_called_once();kg.assert_called_once();jf.assert_called_once()
        self.assertEqual(kg.call_args.args[-1],b'provider-cover')
        self.assertEqual(jf.call_args.args[-1],b'provider-cover')

    def test_existing_images_are_not_replaced(self):
        result,source,kg,jf=self.check(True,True)
        self.assertTrue(result[0]);source.assert_not_called();kg.assert_not_called();jf.assert_not_called()

    def test_existing_komga_series_cover_supplies_missing_jellyfin_cover(self):
        result,source,kg,jf=self.check(True,False)
        self.assertTrue(result[0]);source.assert_not_called();kg.assert_not_called()
        self.assertEqual(jf.call_args.args[-1],b'existing-series-image')

    def test_indexing_delay_is_retryable_without_upload(self):
        result,source,kg,jf=self.check(indexed=False)
        self.assertFalse(result[0]);source.assert_not_called();kg.assert_not_called();jf.assert_not_called()
