import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from routes.profile import prepare_avatar_image, store_avatar
from services.report_generator import render_report_pdf


class TestVercelFeatures(unittest.TestCase):
    def test_avatar_is_validated_and_normalized(self):
        source = BytesIO()
        Image.new("RGB", (1600, 900), "purple").save(source, format="JPEG")

        image_data, content_type, extension = prepare_avatar_image(source.getvalue())

        self.assertEqual(content_type, "image/jpeg")
        self.assertEqual(extension, "jpg")
        with Image.open(BytesIO(image_data)) as image:
            self.assertEqual(image.size, (1024, 576))

    def test_avatar_rejects_non_image_payload(self):
        with self.assertRaises(ValueError):
            prepare_avatar_image(b"not an image")

    @patch("vercel.blob.sync.put_blob")
    def test_avatar_upload_uses_public_blob_storage_on_vercel(self, put_blob):
        put_blob.return_value.url = "https://example.blob.vercel-storage.com/avatar.png"
        with patch.dict("os.environ", {"VERCEL": "1", "BLOB_STORE_ID": "store_test"}):
            url = store_avatar(42, b"image", "image/png", "png")

        self.assertEqual(url, put_blob.return_value.url)
        self.assertEqual(put_blob.call_args.kwargs["access"], "public")

    def test_report_pdf_fallback_returns_pdf_bytes(self):
        import services.report_generator as report_generator

        previous_value = report_generator.WEASYPRINT_AVAILABLE
        report_generator.WEASYPRINT_AVAILABLE = False
        try:
            html = """
                <html>
                    <head>
                        <style>
                            @page {
                                size: A4;
                                @bottom-right { content: "Page " counter(page); }
                                @bottom-left { content: "FinSight AI report"; }
                            }
                        </style>
                    </head>
                    <body>Monthly report</body>
                </html>
            """
            pdf_data = render_report_pdf(html)
        finally:
            report_generator.WEASYPRINT_AVAILABLE = previous_value

        self.assertTrue(pdf_data.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
