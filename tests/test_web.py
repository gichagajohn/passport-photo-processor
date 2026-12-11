import io
import unittest

from app import app, resolve_photo_options
from image_validation import validate_image_file


class WebSmokeTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def test_homepage_renders_studio(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Photo-ready", response.data)
        self.assertIn(b"Add your photos", response.data)

    def test_kenya_profile_is_visible_on_homepage(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Kenya eCitizen registration photo", response.data)
        self.assertIn(b"207", response.data)

    def test_kenya_profile_enforces_square_white_output(self):
        dimensions, background = resolve_photo_options(
            "kenya_ecitizen_registration", "413x531", "413", "531", "light_blue"
        )
        self.assertEqual(dimensions, (207, 207))
        self.assertEqual(background, "white")

    def test_unknown_profile_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_photo_options("unknown", "413x531", "413", "531", "white")

    def test_custom_dimensions_are_bounded(self):
        with self.assertRaises(ValueError):
            resolve_photo_options("", "custom", "9000", "531", "white")

    def test_empty_upload_is_rejected(self):
        response = self.client.post("/process", data={})
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Please choose at least one", response.data)

    def test_unsupported_upload_is_rejected(self):
        response = self.client.post(
            "/process",
            data={"photos": (io.BytesIO(b"not an image"), "notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"No valid JPG or PNG photos", response.data)

    def test_file_with_image_extension_but_invalid_content_is_rejected(self):
        response = self.client.post(
            "/process",
            data={"photos": (io.BytesIO(b"this is not a real image"), "fake.jpg")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"No valid JPG or PNG photos", response.data)

    def test_image_validator_rejects_invalid_bytes(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "broken.png"
            image_path.write_bytes(b"not a png")
            valid, reason = validate_image_file(image_path)
            self.assertFalse(valid)
            self.assertTrue(reason)

    def test_image_validator_rejects_extension_content_mismatch(self):
        import tempfile
        from pathlib import Path
        from PIL import Image

        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "portrait.jpg"
            Image.new("RGB", (8, 8), "white").save(image_path, format="PNG")
            valid, reason = validate_image_file(image_path)
            self.assertFalse(valid)
            self.assertIn("extension", reason)

    def test_invalid_job_id_is_rejected_without_database_lookup(self):
        from app import _get_job
        self.assertIsNone(_get_job("../not-a-job"))

    def test_unknown_download_is_not_found(self):
        response = self.client.get("/download/not-a-real-job")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
