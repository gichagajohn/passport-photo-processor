import io
import unittest

from app import app


class WebSmokeTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.client = app.test_client()

    def test_homepage_renders_studio(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Photo-ready", response.data)
        self.assertIn(b"Add your photos", response.data)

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
        self.assertIn(b"None of the uploaded files", response.data)

    def test_unknown_download_is_not_found(self):
        response = self.client.get("/download/not-a-real-job")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
