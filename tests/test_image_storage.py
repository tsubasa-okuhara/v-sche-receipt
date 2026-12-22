"""画像を Supabase Storage に保存する処理のテスト（偽のクライアントを使う）"""
import io
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

import image_utils  # noqa: E402


class FakeBucket:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def upload(self, path, data, options):
        key = (self.name, path)
        if key in self.store.files:
            raise RuntimeError("Duplicate")
        self.store.files[key] = (data, options)

    def download(self, path):
        return self.store.files[(self.name, path)][0]


class FakeStorage:
    def __init__(self, has_bucket=True, fail_upload=False):
        self.buckets = {image_utils.STORAGE_BUCKET} if has_bucket else set()
        self.files = {}
        self.created = []
        self.fail_upload = fail_upload

    def get_bucket(self, name):
        if name not in self.buckets:
            raise RuntimeError("Bucket not found")
        return {"id": name}

    def create_bucket(self, name, options=None):
        self.created.append((name, options))
        self.buckets.add(name)

    def from_(self, name):
        if self.fail_upload:
            raise RuntimeError("network down")
        return FakeBucket(self, name)


class FakeClient:
    def __init__(self, **kw):
        self.storage = FakeStorage(**kw)


def jpeg_bytes(color=(200, 10, 10)):
    buf = io.BytesIO()
    Image.new("RGB", (40, 60), color).save(buf, format="JPEG")
    return buf.getvalue()


def png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, format="PNG")
    return buf.getvalue()


class TestImageStorage(unittest.TestCase):
    def test_saves_to_storage_and_reads_back(self):
        client = FakeClient()
        data = jpeg_bytes()
        path = image_utils.save_image(data, 0, client=client)
        self.assertTrue(path.startswith("sb://receipt-images/"))
        self.assertTrue(path.endswith(".jpg"))
        self.assertEqual(image_utils.load_image_bytes(path, client=client), data)
        stored = next(iter(client.storage.files.values()))
        self.assertEqual(stored[1]["content-type"], "image/jpeg")

    def test_creates_private_bucket_when_missing(self):
        client = FakeClient(has_bucket=False)
        image_utils.save_image(jpeg_bytes(), 0, client=client)
        self.assertEqual(client.storage.created, [("receipt-images", {"public": False})])

    def test_png_keeps_png_type(self):
        client = FakeClient()
        path = image_utils.save_image(png_bytes(), 0, client=client)
        self.assertTrue(path.endswith(".png"))

    def test_upload_failure_raises_instead_of_saving_locally(self):
        client = FakeClient(fail_upload=True)
        with self.assertRaises(RuntimeError):
            image_utils.save_image(jpeg_bytes(), 0, client=client)

    def test_different_images_same_second_get_different_paths(self):
        now = datetime(2026, 12, 22, 12, 0, 0)
        a = image_utils.build_storage_path(jpeg_bytes((1, 2, 3)), now)
        b = image_utils.build_storage_path(jpeg_bytes((250, 250, 250)), now)
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith("2026/12/receipt_20261222_120000_"))

    def test_missing_storage_file_returns_none(self):
        client = FakeClient()
        self.assertIsNone(image_utils.load_image_bytes("sb://receipt-images/2026/01/none.jpg", client=client))

    def test_old_local_path_that_is_gone_returns_none(self):
        self.assertIsNone(image_utils.load_image_bytes("images/2026/05/receipt_0_x.jpg"))
        self.assertIsNone(image_utils.load_image_for_display("images/2026/05/receipt_0_x.jpg"))


if __name__ == "__main__":
    unittest.main()
