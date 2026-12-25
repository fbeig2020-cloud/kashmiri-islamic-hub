import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.performance_loader import PerformanceDataError, load_performance_data
from src.analytics.performance_model import VideoPerformanceRecord


class TestLoadPerformanceData(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def _write(self, name, content):
        path = self.dir / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_loads_good_file(self):
        path = self._write("good.json", json.dumps([
            {"video_title": "Title A", "views": 100, "likes": 10, "comments": 2, "previous_views": 80}
        ]))

        dataset = load_performance_data(path)

        self.assertEqual(dataset.records, (
            VideoPerformanceRecord(
                video_title="Title A", views=100, likes=10, comments=2, previous_views=80,
            ),
        ))
        self.assertFalse(dataset.is_sample)

    def test_loads_example_sample_file_including_bad_rows(self):
        dataset = load_performance_data(Path("config") / "video_performance.example.json")

        self.assertTrue(dataset.is_sample)
        self.assertEqual(len(dataset.records), 6)
        self.assertTrue(all(isinstance(r, VideoPerformanceRecord) for r in dataset.records))

        bad_row = next(r for r in dataset.records if "Zakat Basics" in r.video_title)
        self.assertEqual(bad_row.likes, 800)
        self.assertEqual(bad_row.views, 500)  # kept as-is, not rejected or corrected

        negative_row = next(r for r in dataset.records if "Ramadan Reminders" in r.video_title)
        self.assertEqual(negative_row.likes, -10)  # kept as-is

    def test_missing_previous_views_is_allowed(self):
        path = self._write("no_previous.json", json.dumps([
            {"video_title": "Title A", "views": 100, "likes": 10, "comments": 2}
        ]))

        dataset = load_performance_data(path)

        self.assertIsNone(dataset.records[0].previous_views)

    def test_missing_file_raises_clear_error(self):
        missing = self.dir / "does_not_exist.json"
        with self.assertRaises(PerformanceDataError) as ctx:
            load_performance_data(missing)
        self.assertIn("not found", str(ctx.exception))

    def test_empty_file_raises_clear_error(self):
        path = self._write("empty.json", "")
        with self.assertRaises(PerformanceDataError) as ctx:
            load_performance_data(path)
        self.assertIn("empty", str(ctx.exception))

    def test_broken_json_raises_clear_error(self):
        path = self._write("broken.json", "{not valid json")
        with self.assertRaises(PerformanceDataError) as ctx:
            load_performance_data(path)
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_missing_fields_raises_clear_error(self):
        path = self._write("missing_field.json", json.dumps([
            {"video_title": "Title A", "views": 100}
        ]))
        with self.assertRaises(PerformanceDataError) as ctx:
            load_performance_data(path)
        self.assertIn("missing fields", str(ctx.exception))

    def test_bad_field_type_raises_clear_error(self):
        path = self._write("bad_value.json", json.dumps([
            {"video_title": "Title A", "views": "not-a-number", "likes": 10, "comments": 2}
        ]))
        with self.assertRaises(PerformanceDataError):
            load_performance_data(path)


if __name__ == "__main__":
    unittest.main()
