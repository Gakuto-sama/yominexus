import unittest
from unittest.mock import patch
import app,admin_ui,i18n


class MangaCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.settings={'komga':{'url':'http://komga.test'},'assembly':{'komga_library':'assembled'},'admin_access':{'username':'test'},'setup_completed':True}

    def test_existing_installations_retain_the_assembly_catalogue(self):
        self.assertEqual(app.manga_komga_library(self.settings),'assembled')
        self.assertIs(app.configure_manga_catalogue(self.settings,{}),self.settings)

    def test_optional_selection_is_validated_and_does_not_change_assembly_destination(self):
        with patch.object(app,'komga_libraries',return_value={'reading':'Manga reading'}):
            settings=app.configure_manga_catalogue(self.settings,{'manga_komga_library':'reading'})
            with self.assertRaises(ValueError):
                app.configure_manga_catalogue(self.settings,{'manga_komga_library':'unknown'})
        self.assertEqual(app.manga_komga_library(settings),'reading')
        self.assertEqual(settings['assembly']['komga_library'],'assembled')
        self.assertNotIn('manga_catalogue',self.settings)

    def test_clearing_or_changing_server_does_not_select_an_unrelated_catalogue(self):
        settings=app.configure_manga_catalogue(self.settings,{'manga_komga_library':''})
        self.assertEqual(app.manga_komga_library(settings),'')
        stale={**self.settings,'manga_catalogue':{'id':'old','server':'http://old-komga'}}
        self.assertEqual(app.manga_komga_library(stale),'')

    def test_library_page_explains_both_manga_library_selectors(self):
        helpers={'jellyfin_libraries':lambda _: {},'komga_libraries':lambda _: {'assembled':'Assembled'},'webtoon_bridge':lambda _: {},'webtoon_library':lambda _: {}}
        with i18n.using('en'):
            html=admin_ui.page('/admin/libraries',{},self.settings,'csrf',helpers)
        self.assertIn('Manga library in Jellyfin',html)
        self.assertIn('Manga catalog in Komga (optional)',html)
        self.assertIn('name="manga_komga_library"',html)
        self.assertIn('name="assembly_komga_library"',html)
        self.assertIn('destination for assembled volumes is configured separately',html)


if __name__=='__main__':unittest.main()
