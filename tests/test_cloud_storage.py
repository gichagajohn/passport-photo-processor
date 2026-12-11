import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cloud_storage
from processor import ProcessingResult


class FakeQuery:
    def __init__(self, data=None, fail=False):
        self.data = data or []
        self.fail = fail
        self.inserted = None

    def insert(self, row):
        self.inserted = row
        return self

    def select(self, *_args):
        return self

    def eq(self, *_args):
        return self

    def gt(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError("database unavailable")
        return SimpleNamespace(data=self.data)


class FakeBucket:
    def __init__(self):
        self.uploaded = []
        self.removed = []

    def upload(self, path, stream, file_options=None):
        self.uploaded.append((path, stream.read(), file_options))
        return {"path": path}

    def remove(self, paths):
        self.removed.extend(paths)
        return {}

    def create_signed_url(self, path, expires, options=None):
        self.signed_options = options
        self.signed_expiry = expires
        return {"signedURL": f"/object/sign/framelab-private/{path}?token=test"}


class FakeClient:
    def __init__(self, query=None):
        self.bucket = FakeBucket()
        self.query = query or FakeQuery()

    class Storage:
        def __init__(self, bucket):
            self.bucket = bucket

        def from_(self, _name):
            return self.bucket

    def __post_init__(self):
        pass

    @property
    def storage(self):
        return self.Storage(self.bucket)

    def table(self, _name):
        return self.query


class CloudStorageTests(unittest.TestCase):
    def test_cloud_mode_is_opt_in(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(cloud_storage.cloud_storage_enabled())
        with patch.dict(os.environ, {"FRAMELAB_STORAGE_BACKEND": "supabase"}):
            self.assertTrue(cloud_storage.cloud_storage_enabled())

    def test_missing_server_secret_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "SUPABASE_URL"):
                cloud_storage._required_settings()

    def test_upload_uses_private_bucket_and_registers_metadata(self):
        fake = FakeClient()
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "result.zip"
            archive.write_bytes(b"zip-data")
            with patch.object(cloud_storage, "_client", return_value=fake):
                key = cloud_storage.upload_job(
                    "a" * 32,
                    archive,
                    ProcessingResult(total=2, successful=2, skipped=0, failed=0, elapsed_seconds=1.25),
                    1_800_000_000,
                )
        self.assertEqual(key, f"jobs/{'a' * 32}/passport_photos.zip")
        self.assertEqual(fake.bucket.uploaded[0][1], b"zip-data")
        self.assertEqual(fake.bucket.uploaded[0][2]["content-type"], "application/zip")
        self.assertEqual(fake.query.inserted["total"], 2)
        self.assertEqual(fake.query.inserted["storage_path"], key)

    def test_signed_download_url_is_short_lived_and_private(self):
        fake = FakeClient()
        with patch.object(cloud_storage, "_client", return_value=fake), patch.dict(
            os.environ,
            {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SECRET_KEY": "server-secret"},
        ):
            url = cloud_storage.create_download_url("jobs/demo/passport_photos.zip")
        self.assertTrue(url.startswith("https://example.supabase.co/storage/v1/object/sign/"))
        self.assertIn("token=test", url)
        self.assertEqual(fake.bucket.signed_expiry, 300)
        self.assertEqual(fake.bucket.signed_options, {"download": True})


if __name__ == "__main__":
    unittest.main()
