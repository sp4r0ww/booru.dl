"""
booru.dl - unit tests
run: python test_server.py
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# stub flask/requests before importing server so it doesn't need them installed
# actually we'll just import the pure functions directly
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "backend"))

# minimal stubs so server.py imports without side effects
import types
flask_stub = types.ModuleType("flask")
flask_stub.Flask = MagicMock(return_value=MagicMock(
    after_request=lambda f: f,
    route=lambda *a, **kw: (lambda f: f),
))
flask_stub.jsonify   = lambda x: x
flask_stub.request   = MagicMock()
flask_stub.send_from_directory = MagicMock()
flask_stub.Response  = MagicMock()
sys.modules.setdefault("flask", flask_stub)
sys.modules.setdefault("requests", MagicMock())

try:
    from backend.server import (  # type: ignore
        normalize_rating, build_filename, sizeof_fmt,
        post_to_dict, best_url, _passes_filters,
    )
except ImportError:
    from server import (  # type: ignore
        normalize_rating, build_filename, sizeof_fmt,
        post_to_dict, best_url, _passes_filters,
    )



class TestNormalizeRating(unittest.TestCase):
    def test_safe_variants(self):
        for v in ("s", "safe", "g", "general", "S", "SAFE"):
            self.assertEqual(normalize_rating(v), "s", f"failed for {v!r}")

    def test_questionable_variants(self):
        for v in ("q", "questionable", "sensitive", "sketchy"):
            self.assertEqual(normalize_rating(v), "q", f"failed for {v!r}")

    def test_explicit_variants(self):
        for v in ("e", "explicit", "unsafe"):
            self.assertEqual(normalize_rating(v), "e", f"failed for {v!r}")

    def test_unknown_defaults_to_safe(self):
        self.assertEqual(normalize_rating("???"), "s")
        self.assertEqual(normalize_rating(None), "s")
        self.assertEqual(normalize_rating(""), "s")


class TestBuildFilename(unittest.TestCase):
    def _post(self, **kwargs):
        return {
            "id": 12345, "rating": "s",
            "image_width": 1920, "image_height": 1080,
            "md5": "abc123",
            "tag_string_artist": "artist_one artist_two",
            "tag_string_character": "char_a char_b char_c",
            "tag_string_copyright": "series_x",
            **kwargs,
        }

    def test_no_template_returns_id(self):
        self.assertEqual(build_filename(self._post(), ""), "12345")

    def test_none_id_returns_unknown(self):
        self.assertEqual(build_filename({"id": None}, ""), "unknown")

    def test_id_token(self):
        self.assertEqual(build_filename(self._post(), "{id}"), "12345")

    def test_artist_first_only(self):
        self.assertEqual(build_filename(self._post(), "{artist}"), "artist_one")

    def test_artists_all(self):
        self.assertEqual(build_filename(self._post(), "{artists}"), "artist_one_artist_two")

    def test_character_first_only(self):
        self.assertEqual(build_filename(self._post(), "{character}"), "char_a")

    def test_characters_all(self):
        self.assertEqual(build_filename(self._post(), "{characters}"), "char_a_char_b_char_c")

    def test_series(self):
        self.assertEqual(build_filename(self._post(), "{series}"), "series_x")

    def test_rating_token(self):
        self.assertEqual(build_filename(self._post(rating="e"), "{rating}"), "e")

    def test_combined_template(self):
        result = build_filename(self._post(), "{id}_{artist}_{character}")
        self.assertEqual(result, "12345_artist_one_char_a")

    def test_empty_artist_stripped(self):
        post = self._post(tag_string_artist="")
        result = build_filename(post, "{id}_{artist}")
        self.assertEqual(result, "12345")

    def test_unknown_token_falls_back_to_id(self):
        result = build_filename(self._post(), "{id}_{nonexistent}")
        self.assertEqual(result, "12345")

    def test_width_height(self):
        result = build_filename(self._post(), "{width}x{height}")
        self.assertEqual(result, "1920x1080")

    def test_sanitize_illegal_chars(self):
        post = self._post(tag_string_artist="art/ist")
        result = build_filename(post, "{artist}")
        self.assertNotIn("/", result)


class TestSizeofFmt(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(sizeof_fmt(512), "512.0 B")

    def test_kilobytes(self):
        self.assertEqual(sizeof_fmt(1024), "1.0 KB")

    def test_megabytes(self):
        self.assertEqual(sizeof_fmt(1024 * 1024), "1.0 MB")

    def test_gigabytes(self):
        self.assertEqual(sizeof_fmt(1024 ** 3), "1.0 GB")


class TestBestUrl(unittest.TestCase):
    def test_moebooru_prefers_file_url(self):
        post = {"file_url": "https://cdn.yande.re/img.png", "jpeg_url": "https://cdn.yande.re/img.jpg"}
        url, ext = best_url(post, "moebooru")
        self.assertEqual(url, "https://cdn.yande.re/img.png")
        self.assertEqual(ext, ".png")

    def test_moebooru_falls_back_to_jpeg(self):
        post = {"file_url": "", "jpeg_url": "https://cdn.yande.re/img.jpg"}
        url, ext = best_url(post, "moebooru")
        self.assertEqual(url, "https://cdn.yande.re/img.jpg")
        self.assertEqual(ext, ".jpg")

    def test_danbooru_uses_file_url(self):
        post = {"file_url": "https://cdn.donmai.us/img.webm"}
        url, ext = best_url(post, "danbooru")
        self.assertEqual(ext, ".webm")

    def test_missing_url_returns_empty(self):
        url, ext = best_url({}, "moebooru")
        self.assertEqual(url, "")
        self.assertEqual(ext, "")


class TestPassesFilters(unittest.TestCase):
    RO = {"s": 0, "q": 1, "e": 2}

    def _post(self, rating="s", tags="foo bar", w=1920, h=1080):
        return {"rating": rating, "tags": tags, "width": w, "height": h}

    def test_passes_all(self):
        self.assertTrue(_passes_filters(self._post(), self.RO, "s", "e", set(), 0, 0))

    def test_blocked_by_min_rating(self):
        self.assertFalse(_passes_filters(self._post("s"), self.RO, "q", "e", set(), 0, 0))

    def test_blocked_by_max_rating(self):
        self.assertFalse(_passes_filters(self._post("e"), self.RO, "s", "q", set(), 0, 0))

    def test_blocked_by_blacklist(self):
        self.assertFalse(_passes_filters(self._post(tags="foo yaoi"), self.RO, "s", "e", {"yaoi"}, 0, 0))

    def test_passes_blacklist_no_match(self):
        self.assertTrue(_passes_filters(self._post(tags="foo bar"), self.RO, "s", "e", {"yaoi"}, 0, 0))

    def test_blocked_by_min_width(self):
        self.assertFalse(_passes_filters(self._post(w=800), self.RO, "s", "e", set(), 1920, 0))

    def test_blocked_by_min_height(self):
        self.assertFalse(_passes_filters(self._post(h=600), self.RO, "s", "e", set(), 0, 1080))

    def test_passes_resolution(self):
        self.assertTrue(_passes_filters(self._post(w=1920, h=1080), self.RO, "s", "e", set(), 1920, 1080))


class TestPostToDict(unittest.TestCase):
    def test_moebooru_normalization(self):
        raw = {
            "id": 1, "file_url": "https://cdn.yande.re/img.png",
            "preview_url": "https://cdn.yande.re/prev.jpg",
            "sample_url":  "https://cdn.yande.re/samp.jpg",
            "rating": "q", "width": 1920, "height": 1080,
            "file_size": 1024, "md5": "abc",
            "tags": "foo bar",
        }
        d = post_to_dict(raw, "moebooru")
        self.assertEqual(d["id"], 1)
        self.assertEqual(d["rating"], "q")
        self.assertEqual(d["ext"], ".png")

    def test_danbooru_uses_preview_file_url(self):
        raw = {
            "id": 2, "file_url": "https://cdn.donmai.us/img.jpg",
            "preview_file_url": "https://cdn.donmai.us/prev.jpg",
            "large_file_url":   "https://cdn.donmai.us/large.jpg",
            "rating": "g", "image_width": 800, "image_height": 600,
        }
        d = post_to_dict(raw, "danbooru")
        self.assertEqual(d["preview_url"], "https://cdn.donmai.us/prev.jpg")
        self.assertEqual(d["sample_url"],  "https://cdn.donmai.us/large.jpg")
        self.assertEqual(d["rating"], "s")  # "g" normalizes to "s"


if __name__ == "__main__":
    unittest.main(verbosity=2)