# -*- coding: utf-8 -*-
"""Deterministic QR detection, poster fallback and image boundary tests."""

import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from helpers import SRC_DIR  # noqa: F401

from radar.classify import ClassificationResult
from radar.db import Database
from radar.media import MediaProcessor


class Response:
    def __init__(self, content: bytes, content_type: str = "image/png"):
        self.content = content
        self.status_code = 200
        self.headers = {"Content-Type": content_type}

    def raise_for_status(self):
        return None


class Session:
    def __init__(
        self,
        content: bytes,
        content_type: str = "image/png",
        routes: dict[str, bytes] | None = None,
    ):
        self.content = content
        self.content_type = content_type
        self.routes = routes or {}
        self.calls = []

    def get(self, url: str, timeout: int = 15):
        self.calls.append(url)
        return Response(self.routes.get(url, self.content), self.content_type)


def png_bytes(image) -> bytes:
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    return encoded.tobytes()


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = Database(self.root / "radar.db")
        self.db.initialize()
        self.db.sync_sources([{"name": "北化生物圈", "enabled": True}])
        self.db.save_article(
            self.db.source_id("北化生物圈"),
            {
                "title": "活动报名",
                "url": "https://mp.weixin.qq.com/s/a",
                "provider": "feedwe",
                "external_id": "f1",
                "source_verification": "verified",
                "classification": ClassificationResult(article_kind="活动候选"),
            },
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_standard_qr_is_cropped_and_decoded(self):
        encoder = cv2.QRCodeEncoder_create()
        qr = encoder.encode("https://example.com/signup")
        qr = cv2.resize(qr, (600, 600), interpolation=cv2.INTER_NEAREST)
        session = Session(png_bytes(qr))
        processor = MediaProcessor(self.db, session, self.root / "media")
        status = processor.process_article_images(
            1, ["https://mmbiz.qpic.cn/test/qr"], source_verified=True
        )
        self.assertEqual(status, "decoded")
        items = self.db.media_for_article(1)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["purpose"], "qr")
        self.assertEqual(items[0]["decoded_url"], "https://example.com/signup")
        self.assertTrue((self.root / "media" / items[0]["storage_path"]).is_file())

    def test_plain_image_becomes_poster_fallback(self):
        image = np.full((400, 300, 3), 255, dtype=np.uint8)
        session = Session(png_bytes(image))
        processor = MediaProcessor(self.db, session, self.root / "media")
        status = processor.process_article_images(
            1, ["https://mmbiz.qpic.cn/test/poster"], source_verified=True
        )
        self.assertEqual(status, "poster_fallback")
        self.assertEqual(self.db.media_for_article(1)[0]["purpose"], "poster")

    def test_qr_detection_does_not_depend_on_first_twelve_images(self):
        plain = png_bytes(np.full((120, 120, 3), 255, dtype=np.uint8))
        encoder = cv2.QRCodeEncoder_create()
        qr = encoder.encode("https://example.com/late-signup")
        qr = cv2.resize(qr, (600, 600), interpolation=cv2.INTER_NEAREST)
        urls = [f"https://mmbiz.qpic.cn/test/image-{index}" for index in range(13)]
        session = Session(plain, routes={urls[-1]: png_bytes(qr)})
        processor = MediaProcessor(self.db, session, self.root / "media")

        status = processor.process_article_images(1, urls, source_verified=True)

        self.assertEqual(status, "decoded")
        self.assertEqual(len(session.calls), 13)
        self.assertEqual(self.db.media_for_article(1)[0]["purpose"], "qr")

    def test_unverified_or_unapproved_host_is_not_downloaded(self):
        session = Session(png_bytes(np.zeros((50, 50, 3), dtype=np.uint8)))
        processor = MediaProcessor(self.db, session, self.root / "media")
        self.assertEqual(
            processor.process_article_images(
                1, ["https://mmbiz.qpic.cn/test/a"], source_verified=False
            ),
            "missing",
        )
        self.assertEqual(
            processor.process_article_images(
                1, ["https://evil.example/image.png"], source_verified=True
            ),
            "missing",
        )
        self.assertEqual(session.calls, [])

    def test_mime_mismatch_is_rejected(self):
        session = Session(
            png_bytes(np.zeros((50, 50, 3), dtype=np.uint8)), "text/html"
        )
        processor = MediaProcessor(self.db, session, self.root / "media")
        self.assertEqual(
            processor.process_article_images(
                1, ["https://mmbiz.qpic.cn/test/not-image"], source_verified=True
            ),
            "missing",
        )
        self.assertEqual(self.db.media_for_article(1), [])


if __name__ == "__main__":
    unittest.main()
