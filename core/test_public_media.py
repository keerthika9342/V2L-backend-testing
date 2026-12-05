from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from django.http import Http404
from django.test import RequestFactory, override_settings

from core.urls import serve_public_media


class PublicMediaTests(unittest.TestCase):
    def test_serves_whitelisted_media_when_debug_is_disabled(self):
        with TemporaryDirectory() as directory:
            media_file = Path(directory) / 'esevai' / 'application_steps' / 'step.png'
            media_file.parent.mkdir(parents=True)
            media_file.write_bytes(b'image data')

            with override_settings(MEDIA_ROOT=directory, DEBUG=False):
                response = serve_public_media(
                    RequestFactory().get('/media/esevai/application_steps/step.png'),
                    'esevai/application_steps/step.png',
                )

            try:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'image/png')
                self.assertEqual(b''.join(response.streaming_content), b'image data')
            finally:
                response.close()

    def test_rejects_paths_outside_public_media_prefixes_and_traversal(self):
        invalid_paths = (
            'private/secret.png',
            'esevai/application_steps/../secret.png',
            r'esevai\application_steps\..\secret.png',
        )

        for path in invalid_paths:
            with self.subTest(path=path), self.assertRaises(Http404):
                serve_public_media(RequestFactory().get('/media/'), path)
