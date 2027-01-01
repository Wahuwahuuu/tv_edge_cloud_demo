"""Local fixtures only. No fixture names or pictures are sent to an online service."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tv_demo.television import artwork
from tv_demo.television.artwork_sync import ArtworkSync
from tv_demo.television.catalog import Catalog
from tv_demo.television.device import Television
from tv_demo.television.session import TVEnvironment


def film(title):
    return SimpleNamespace(title=title, series="", show="")


class MatchingTests(TestCase):
    def test_clean_title_and_year_without_losing_sequels(self):
        q = artwork.query_for(film("《长夜2》（2022）.1080p.WEB-DL.x264-Group"))
        self.assertEqual((q.title, q.year, q.kind), ("长夜2", "2022", "movie"))
        self.assertEqual(artwork.query_for(film("假日1988")).title, "假日1988")
        self.assertEqual(artwork.query_for(film("2012")).title, "2012")
        show = SimpleNamespace(series="旅途 (2015)", show="series-xyz", title="旅途 · 第2季 第5集")
        self.assertEqual(artwork.query_for(show), artwork.Query("旅途", "series", "2015"))
        for name in ("VID_20260101", "IMG_1234", "屏幕录制 2024", "/Users/me/private",
                     r"C:\test\file", "URL?token", "S01E02", "001", "we@home", "xx\nfoo"):
            with self.subTest(name=name):
                self.assertIsNone(artwork.query_for(film(name)))

    @patch.object(artwork, "fetch")
    def test_only_confirmed_translations_of_the_right_type(self, fetch):
        hits = [{"id": "tt0000001", "type": "series", "name": "旅途"},
                {"id": "tt0000002", "type": "movie", "name": "Another Film"},
                {"id": "tt0000003", "type": "movie", "name": "Journey", "releaseInfo": "2014"}]
        fetch.side_effect = [json.dumps({"metas": hits}),
                             json.dumps({"search": [{"id": "Q11", "match": {"text": "旅途"}},
                                                   {"id": "Q12", "match": {"text": "旅途外传"}}]}),
                             json.dumps({"entities": {"Q11": {"claims": {"P345": [
                                 {"mainsnak": {"snaktype": "value", "datavalue": {"value": "tt0000003"}}}
                             ]}}}})]
        found, choices = artwork.candidates(artwork.query_for(film("旅途")), lambda: True)
        self.assertEqual((found, choices), ("tt0000003", []))
        self.assertNotIn("Q12", fetch.call_args.args[1])
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ["v3-cinemeta.strem.io", "www.wikidata.org", "www.wikidata.org"])

    @patch.object(artwork, "fetch")
    def test_remakes_year_conflict_and_nonexact_match(self, fetch):
        hits = [{"id": "tt0000001", "type": "movie", "name": "Test", "releaseInfo": "2010"},
                {"id": "tt0000002", "type": "movie", "name": "Test", "releaseInfo": "2024"},
                {"id": "bad-id", "type": "movie", "name": "Test", "releaseInfo": "2024"}]
        fetch.return_value = json.dumps({"metas": hits})
        def lookup(title):
            return artwork.candidates(artwork.query_for(film(title)), lambda: True)
        winner, choices = lookup("Test")
        self.assertFalse(winner)
        self.assertEqual(len(choices), 2)
        self.assertEqual(lookup("Test (2024)"), ("tt0000002", []))
        self.assertEqual(lookup("Test (1999)"), ("", []))
        with patch.object(artwork, "_wikidata_ids", return_value=set()):
            self.assertFalse(lookup("Test Two")[0])

    @patch.object(artwork, "fetch")
    def test_images_reject_bad_data_and_user_supplied_urls(self, fetch):
        for raw in (b"<html>404", b"<svg/>", b"\x89PNG\r\n\x1a\n", b"RIFFxxxxWEBP"):
            fetch.return_value = raw
            with self.assertRaises(ValueError):
                artwork.download("tt1234567", "poster", lambda: True)
        fetch.reset_mock()
        with self.assertRaises(ValueError):
            artwork.download("https://example.org", "poster", lambda: True)
        fetch.assert_not_called()


class AutoArtworkTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root / "media_sensitive"
        self.cache = self.root / "runtime/artwork"
        self.stock = self.root / "media"
        self.stock.mkdir()
        (self.stock / "spring.mp4").write_bytes(b"stock")
        self.lookup = self.mock("candidates", ("tt0000123", []))
        self.download = self.mock("download", (".png", b"picture"))

    def mock(self, name, result):
        mock = patch.object(artwork, name, return_value=result)
        self.addCleanup(mock.stop)
        return mock.start()

    def add(self, filename, data=b"media"):
        path = self.private / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def start(self):
        self.cat = Catalog(self.stock, personal_directory=self.private, artwork_dir=self.cache)
        self.env = TVEnvironment(Television(self.cat))
        self.sync = ArtworkSync(self.env, Event())
        return self.sync

    def test_opt_in_device_offline_and_offline_reuse(self):
        self.add("电影/旅途.mp4")
        sync = self.start()
        sync.process_one()
        self.assertFalse(sync.enabled)
        sync.configure({"enabled": True})
        self.env.tv.tv.wifi_enabled = False
        sync.process_one()
        self.env.tv.tv.wifi_enabled = True
        self.env.tv.tv.power = "OFF"
        sync.process_one()
        self.lookup.assert_not_called()
        self.env.tv.tv.power = "ON"
        sync.process_one()
        self.assertEqual(sync.status()["cached"], 1)
        self.assertEqual(self.download.call_count, 3)
        self.assertEqual(self.lookup.call_args.args[0].title, "旅途")
        self.assertFalse(self.cat.items["spring"].poster)
        item = next(i for i in self.cat.items.values() if i.personal)
        for image in (item.poster, item.title_art, item.backdrop):
            self.assertRegex(image, r"^/media/[a-f0-9]+\.png$")
            self.assertEqual(self.cat.files[image].read_bytes(), b"picture")
        self.assertTrue(self.start().enabled)
        self.sync.configure({"enabled": False})
        self.assertFalse(self.start().enabled)
        self.assertEqual(self.sync.status()["cached"], 1)
        self.assertEqual(len(self.cat.art_requests), 0)
        self.sync.process_one()
        self.lookup.assert_called_once()
        self.assertFalse(Catalog(self.stock, artwork_dir=self.cache).art_requests)
        self.assertFalse(Catalog(self.private, artwork_dir=self.cache).art_requests)

    def test_group_once_fill_gaps_only_and_prefer_manual_on_rescan(self):
        self.add("剧集/旅途/第一季/E01.mp4")
        self.add("剧集/旅途/第二季/S02E02.mp4")
        printed = self.add("剧集/旅途/cover.webp")
        logo = self.add("剧集/旅途/clearlogo.png")
        sync = self.start()
        sync.configure({"enabled": True})
        sync.process_one()
        self.assertEqual(self.lookup.call_args.args[0], artwork.Query("旅途", "series", ""))
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.download.call_args.args[1], "backdrop")
        original = self.cat.version
        self.add("剧集/旅途/第二季/E03.mp4")
        scene = self.add("剧集/旅途/fanart.jpg")
        self.cat.discover()
        self.assertGreater(self.cat.version, original)
        for item in self.cat.items.values():
            if item.show:
                self.assertEqual(self.cat.files[item.title_art], logo)
                self.assertFalse(item.auto_title)
                self.assertEqual(self.cat.files[item.cover], printed)
                self.assertEqual(self.cat.files[item.backdrop], scene)
        sync.process_one()
        self.lookup.assert_called_once()

    def test_preexisting_complete_local_art_never_queried_even_with_late_probe(self):
        self.add("电影/星河.mp4")
        sync = self.start()
        item = next(i for i in self.cat.items.values() if i.personal)
        poster = self.add("电影/星河.jpg")
        self.add(".titles/" + item.id + ".png")
        self.add(".titles/" + item.id + ".backdrop.jpg")
        self.cat.discover()
        self.cat.apply_probe(item.id, 8, self.add("frame.jpg"))
        self.assertEqual(self.cat.files[self.cat.items[item.id].cover], poster)
        sync.configure({"enabled": True})
        sync.process_one()
        self.lookup.assert_not_called()

    def test_choose_only_existing_candidates_and_preserve_match_after_a_partial_download(self):
        self.add("电影/前夜.mp4")
        sync = self.start()
        opts = [{"name": "Night", "year": "2015", "id": "tt2222222"}]
        self.lookup.return_value = ("", opts)
        sync.configure({"enabled": True})
        sync.process_one()
        sync.process_one()
        self.lookup.assert_called_once()
        self.download.assert_not_called()
        key = sync.status()["choices"][0]["key"]
        with self.assertRaises(ValueError):
            sync.configure({"key": key, "id": "tt0000000"})
        sync.configure({"key": key, "id": "tt2222222"})
        self.download.side_effect = [(".jpg", b"p"), OSError(), (".png", b"l")]
        sync.process_one()
        self.assertEqual(sync.status()["failed"], 1)
        self.download.side_effect = None
        sync = self.start()
        sync.process_one()
        self.assertEqual(self.download.call_count, 3)
        sync.configure({"retry": True})
        sync.process_one()
        self.assertEqual(self.download.call_count, 4)
        self.assertEqual(self.download.call_args.args[:2], ("tt2222222", "backdrop"))
        self.lookup.assert_called_once()
        self.assertFalse(self.cat.art_requests)

    def test_disable_mid_request_and_reject_invalid_flags(self):
        self.add("电影/果园.mp4")
        sync = self.start()
        for body in ({"enabled": 1}, {"enabled": "false"}, {"enabled": True, "url": "file:///tmp"}):
            with self.assertRaises(ValueError):
                sync.configure(body)
        def disable(*args):
            sync.configure({"enabled": False})
            return ".png", b"image"
        self.download.side_effect = disable
        sync.configure({"enabled": True})
        sync.process_one()
        self.download.assert_called_once()
        self.assertFalse(sync.enabled)
        self.assertFalse(list(self.cache.rglob("*.png")))

    def test_temporary_outage_retries_without_user_action_and_no_duplicate_download(self):
        self.add("电影/旅途 (2019).1080p.WEB-DL.mp4")
        self.lookup.side_effect = [OSError(), ("tt1111111", [])]
        sync = self.start()
        sync.configure({"enabled": True})
        start = time.time()
        with patch("tv_demo.television.artwork_sync.time.time", return_value=start):
            sync.process_one()
            self.assertEqual(sync.status()["failed"], 1)
            sync.process_one()
            self.lookup.assert_called_once()
        with patch("tv_demo.television.artwork_sync.time.time", return_value=start + 21):
            sync.process_one()
            self.assertEqual(sync.status()["cached"], 1)
        self.assertEqual(self.download.call_count, 3)
        item = next(i for i in self.cat.items.values() if i.personal)
        self.assertEqual((item.art_label, item.art_year), ("旅途", "2019"))
        self.assertTrue(item.title.endswith("WEB-DL"))
        sync.process_one()
        self.assertEqual(self.lookup.call_count, 2)

    def test_manual_replacement_of_cached_image_wins(self):
        self.add("电影/岛.mp4")
        sync = self.start()
        sync.configure({"enabled": True})
        sync.process_one()
        movies = lambda: next(i for i in self.cat.items.values() if i.personal)
        movie = movies()
        self.assertTrue(movie.auto_title)
        logo = self.add("电影/岛-logo.png")
        self.cat.discover()
        self.assertFalse(movies().auto_title)
        self.assertEqual(self.cat.files[movies().title_art], logo)
        self.assertEqual(movies().backdrop, movie.backdrop)
        self.assertEqual(movies().poster, movie.poster)
        self.assertFalse(self.cat.art_requests)

    def test_file_drop_waits_for_stable_size_then_manual_poster(self):
        sync = self.start()
        sync._watch()
        file = self.add("电影/旅途.mp4")
        sync._watch()
        file.write_bytes(b"larger file")
        sync._watch()
        self.assertEqual(len(self.cat.items), 1)
        sync._watch()
        self.assertEqual(len(self.cat.items), 2)
        image = self.add("电影/旅途-poster.jpg")
        for _ in range(2):
            sync._watch()
        movie = next(i for i in self.cat.items.values() if i.personal)
        self.assertEqual(self.cat.files[movie.poster], image)
        self.lookup.assert_not_called()
