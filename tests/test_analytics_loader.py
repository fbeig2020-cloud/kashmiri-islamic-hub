import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.loader import AudienceDataError, AudienceDataset, load_audience_data
from src.analytics.model import AudienceRecord


class TestLoadAudienceData(unittest.TestCase):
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
            {
                "video_title": "Title A",
                "topic": "fasting",
                "views": 100,
                "likes": 10,
                "comments": ["nice video", "more please"],
            }
        ]))

        dataset = load_audience_data(path)

        self.assertEqual(dataset.records, (
            AudienceRecord(
                video_title="Title A",
                topic="fasting",
                views=100,
                likes=10,
                comments=("nice video", "more please"),
            ),
        ))
        self.assertFalse(dataset.is_sample)  # a plain array never says it is sample

    def test_loads_example_sample_file(self):
        dataset = load_audience_data(Path("config") / "audience_data.example.json")
        self.assertEqual(len(dataset.records), 2)
        self.assertTrue(all(isinstance(r, AudienceRecord) for r in dataset.records))
        self.assertTrue(dataset.is_sample)

    def test_object_with_is_sample_true_marks_dataset_as_sample(self):
        path = self._write("sample_wrapped.json", json.dumps({
            "is_sample": True,
            "records": [
                {
                    "video_title": "Title A",
                    "topic": "fasting",
                    "views": 100,
                    "likes": 10,
                    "comments": [],
                }
            ],
        }))

        dataset = load_audience_data(path)

        self.assertTrue(dataset.is_sample)
        self.assertEqual(len(dataset.records), 1)

    def test_object_without_is_sample_defaults_to_not_sample(self):
        path = self._write("wrapped.json", json.dumps({
            "records": [
                {
                    "video_title": "Title A",
                    "topic": "fasting",
                    "views": 100,
                    "likes": 10,
                    "comments": [],
                }
            ],
        }))

        dataset = load_audience_data(path)

        self.assertFalse(dataset.is_sample)

    def test_is_sample_must_be_a_boolean(self):
        path = self._write("bad_is_sample.json", json.dumps({
            "is_sample": "yes",
            "records": [],
        }))
        with self.assertRaises(AudienceDataError) as ctx:
            load_audience_data(path)
        self.assertIn("is_sample", str(ctx.exception))

    def test_missing_file_raises_clear_error(self):
        missing = self.dir / "does_not_exist.json"
        with self.assertRaises(AudienceDataError) as ctx:
            load_audience_data(missing)
        self.assertIn("not found", str(ctx.exception))

    def test_empty_file_raises_clear_error(self):
        path = self._write("empty.json", "")
        with self.assertRaises(AudienceDataError) as ctx:
            load_audience_data(path)
        self.assertIn("empty", str(ctx.exception))

    def test_broken_json_raises_clear_error(self):
        path = self._write("broken.json", "{not valid json")
        with self.assertRaises(AudienceDataError) as ctx:
            load_audience_data(path)
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_non_array_raises_clear_error(self):
        path = self._write("object.json", json.dumps({"video_title": "x"}))
        with self.assertRaises(AudienceDataError) as ctx:
            load_audience_data(path)
        self.assertIn("JSON array", str(ctx.exception))

    def test_missing_fields_raises_clear_error(self):
        path = self._write("missing_field.json", json.dumps([
            {"video_title": "Title A", "topic": "fasting", "views": 100}
        ]))
        with self.assertRaises(AudienceDataError) as ctx:
            load_audience_data(path)
        self.assertIn("missing fields", str(ctx.exception))

    def test_bad_field_value_raises_clear_error(self):
        path = self._write("bad_value.json", json.dumps([
            {
                "video_title": "Title A",
                "topic": "fasting",
                "views": "not-a-number",
                "likes": 10,
                "comments": [],
            }
        ]))
        with self.assertRaises(AudienceDataError):
            load_audience_data(path)


if __name__ == "__main__":
    unittest.main()
