import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


spec = importlib.util.spec_from_file_location("manga_app", Path(__file__).with_name("app.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.bridge = patch.object(app, "webtoon_bridge", return_value={"jellyfin_id": "library"})
        self.bridge.start()
        self.addCleanup(self.bridge.stop)

    def test_explicit_komga_mapping_requires_a_visible_jellyfin_library(self):
        service = {"url": "http://jellyfin.test"}
        visible = {"Items": [{"Id": "library"}]}
        with patch.object(app, "request", side_effect=[visible, [{"Id": "library"}]]) as api:
            app.require_visible_jellyfin_library(service, "book", "user", "token")
        self.assertTrue(all(call.kwargs["jellyfin_token"] == "token" for call in api.call_args_list))
        with patch.object(app, "request", side_effect=[visible, [{"Id": "other-library"}]]):
            with self.assertRaises(app.ModuleAccessDenied):
                app.require_visible_jellyfin_library(service, "book", "user", "token")

    def navigate(self, current, chapters, parent="series"):
        def request(service, path, **kwargs):
            query = parse_qs(urlsplit(path).query)
            start = int(query["startIndex"][0])
            return {"Items": chapters[start:start + 200], "TotalRecordCount": len(chapters)}

        with patch.object(app, "request", side_effect=request) as api:
            result = app.webtoon_navigation({"jellyfin": {}},
                {"Id": current, "ParentId": parent, "Path": "/series/current.cbz"}, "user", "token")
        return result, api.call_count

    def test_navigation_across_jellyfin_page_boundary(self):
        chapters = [{"Id": str(i), "Path": f"/series/{i}.cbz"} for i in range(405)]
        result, calls = self.navigate("199", chapters)
        self.assertEqual(result, {"previousId": "198", "nextId": "200", "position": 200, "total": 405})
        self.assertEqual(calls, 3)

    def test_first_and_last_chapter(self):
        chapters = [{"Id": "A", "Path": "/series/1.cbz"}, {"Id": "B", "Path": "/series/2.cbz"}]
        self.assertIsNone(self.navigate("a", chapters)[0]["previousId"])
        self.assertIsNone(self.navigate("b", chapters)[0]["nextId"])

    def test_excludes_other_folders_and_non_cbz_files(self):
        chapters = [{"Id": "a", "Path": "/series/1.cbz"},
                    {"Id": "foreign", "Path": "/other/2.cbz"},
                    {"Id": "pdf", "Path": "/series/2.pdf"},
                    {"Id": "b", "Path": "/series/3.CBZ"}]
        self.assertEqual(self.navigate("a", chapters)[0]["nextId"], "b")

    def test_library_root_never_links_unrelated_books(self):
        result, calls = self.navigate("a", [], parent="library")
        self.assertIsNone(result["nextId"])
        self.assertEqual(calls, 0)

    def test_missing_current_chapter_is_an_error_not_end_of_series(self):
        with self.assertRaises(ValueError):
            self.navigate("missing", [{"Id": "a", "Path": "/series/1.cbz"}])


if __name__ == "__main__":
    unittest.main()
