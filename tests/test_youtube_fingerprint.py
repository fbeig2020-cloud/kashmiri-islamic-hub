import hashlib
import tempfile
import unittest
from pathlib import Path

from src.youtube.fingerprint import FingerprintError, hash_file


class HashFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_hash_matches_plain_sha256(self):
        path = self.tmp_path / "video.mp4"
        path.write_bytes(b"pretend video bytes")

        self.assertEqual(hash_file(path), hashlib.sha256(b"pretend video bytes").hexdigest())

    def test_same_bytes_same_hash(self):
        path = self.tmp_path / "video.mp4"
        path.write_bytes(b"same content")

        self.assertEqual(hash_file(path), hash_file(path))

    def test_different_bytes_different_hash(self):
        a = self.tmp_path / "a.mp4"
        b = self.tmp_path / "b.mp4"
        a.write_bytes(b"content one")
        b.write_bytes(b"content two")

        self.assertNotEqual(hash_file(a), hash_file(b))

    def test_one_changed_byte_changes_hash(self):
        path = self.tmp_path / "video.mp4"
        path.write_bytes(b"original bytes")
        before = hash_file(path)

        path.write_bytes(b"0riginal bytes")

        self.assertNotEqual(hash_file(path), before)

    def test_empty_file_hashes_like_empty_sha256(self):
        path = self.tmp_path / "empty.mp4"
        path.write_bytes(b"")

        self.assertEqual(hash_file(path), hashlib.sha256(b"").hexdigest())

    def test_large_file_is_read_in_chunks(self):
        path = self.tmp_path / "big.mp4"
        content = b"x" * (3 * 1024 * 1024 + 7)  # bigger than one chunk
        path.write_bytes(content)

        self.assertEqual(hash_file(path), hashlib.sha256(content).hexdigest())

    def test_missing_file_raises_fingerprint_error(self):
        missing = self.tmp_path / "does_not_exist.mp4"

        with self.assertRaises(FingerprintError):
            hash_file(missing)


if __name__ == "__main__":
    unittest.main()
