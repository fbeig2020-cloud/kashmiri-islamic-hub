"""Fingerprint a file by the exact bytes on disk.

A fingerprint is a sha256 hash of the file's content. Same bytes, same
fingerprint, every time; one byte different and the fingerprint changes.
This is how an approval can be tied to one exact file: store the
fingerprint at approval time, and before any later use of the file,
hash it again and compare.

The file is read in chunks so a large video does not have to fit in
memory at once.
"""

import hashlib
from pathlib import Path

_CHUNK_SIZE = 1024 * 1024  # 1 MiB


class FingerprintError(Exception):
    """The file could not be read to fingerprint it."""


def hash_file(path) -> str:
    """Return the sha256 hex digest of the file at path.

    Raises FingerprintError if the file does not exist or cannot be read.
    """
    path = Path(path)
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(_CHUNK_SIZE), b""):
                digest.update(chunk)
    except OSError as err:
        raise FingerprintError(f"Could not read {path} to fingerprint it: {err}") from err
    return digest.hexdigest()
