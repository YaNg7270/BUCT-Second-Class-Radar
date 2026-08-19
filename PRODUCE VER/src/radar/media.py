# -*- coding: utf-8 -*-
"""Verified WeChat image cache and deterministic standard-QR detection."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import cv2
import numpy as np

from .config import MEDIA_DIR, REQUEST_TIMEOUT_SECONDS
from .db import Database

logger = logging.getLogger("radar.media")

ALLOWED_IMAGE_HOSTS = {
    "mmbiz.qpic.cn",
    "mmbiz.qlogo.cn",
    "wx.qlogo.cn",
}
# 图片顺序没有语义。扫描上限只是防止异常页面造成无界网络请求，不能作为
# 二维码或活动判断条件；正常公众号正文会扫描全部图片。
MAX_IMAGES_PER_ARTICLE = 60
MAX_TOTAL_IMAGE_BYTES = 40 * 1024 * 1024
MAX_POSTERS = 3
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 20_000_000
ALLOWED_MIME = {"image/jpeg", "image/png", "image/gif", "image/webp"}


@dataclass
class DecodedImage:
    content: bytes
    image: Any
    mime_type: str
    sha256: str
    width: int
    height: int


def _safe_image_url(url: str) -> bool:
    parsed = urlparse(url or "")
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in ALLOWED_IMAGE_HOSTS


def _mime_from_bytes(content: bytes) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return ""


class MediaProcessor:
    def __init__(
        self,
        database: Database,
        session: Any,
        media_root: Path = MEDIA_DIR,
    ) -> None:
        self.database = database
        self.session = session
        self.media_root = Path(media_root)

    def process_article_images(
        self, article_id: int, image_urls: list[str], *, source_verified: bool
    ) -> str:
        if not source_verified:
            return "missing"
        candidates: list[DecodedImage] = []
        total_bytes = 0
        for url in image_urls[:MAX_IMAGES_PER_ARTICLE]:
            if not _safe_image_url(url):
                continue
            try:
                item = self._download(url)
            except Exception as exc:  # noqa: BLE001 one image must not block article
                logger.warning("正文图片处理失败：%s", type(exc).__name__)
                continue
            if total_bytes + len(item.content) > MAX_TOTAL_IMAGE_BYTES:
                logger.warning("正文图片累计大小达到安全上限，停止继续扫描")
                break
            total_bytes += len(item.content)
            qr = self._decode_standard_qr(item.image)
            if qr is not None:
                crop, decoded_text = qr
                ok, encoded = cv2.imencode(".png", crop)
                if not ok:
                    continue
                content = encoded.tobytes()
                digest = hashlib.sha256(content).hexdigest()
                relative = self._store(article_id, digest, ".png", content)
                height, width = crop.shape[:2]
                decoded_url = (
                    decoded_text
                    if decoded_text.lower().startswith(("http://", "https://"))
                    else ""
                )
                self.database.add_media(
                    article_id,
                    purpose="qr",
                    storage_path=relative,
                    mime_type="image/png",
                    size_bytes=len(content),
                    width=width,
                    height=height,
                    sha256=digest,
                    qr_status="decoded",
                    decoded_url=decoded_url,
                )
                return "decoded"

            candidates.append(item)
            candidates.sort(
                key=lambda candidate: candidate.width * candidate.height,
                reverse=True,
            )
            del candidates[MAX_POSTERS:]

        for item in candidates:
            extension = {
                "image/jpeg": ".jpg",
                "image/png": ".png",
                "image/gif": ".gif",
                "image/webp": ".webp",
            }[item.mime_type]
            relative = self._store(article_id, item.sha256, extension, item.content)
            self.database.add_media(
                article_id,
                purpose="poster",
                storage_path=relative,
                mime_type=item.mime_type,
                size_bytes=len(item.content),
                width=item.width,
                height=item.height,
                sha256=item.sha256,
                qr_status="poster_fallback",
            )
        return "poster_fallback" if candidates else "missing"

    def _download(self, url: str) -> DecodedImage:
        response = self.session.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        content = bytes(response.content)
        if not content or len(content) > MAX_IMAGE_BYTES:
            raise ValueError("image_size_rejected")
        mime = _mime_from_bytes(content)
        header_mime = str(getattr(response, "headers", {}).get("Content-Type", ""))
        header_mime = header_mime.split(";", 1)[0].strip().lower()
        if mime not in ALLOWED_MIME or (header_mime and header_mime not in ALLOWED_MIME):
            raise ValueError("image_mime_rejected")
        image = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("image_decode_failed")
        height, width = image.shape[:2]
        if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
            raise ValueError("image_pixels_rejected")
        return DecodedImage(
            content=content,
            image=image,
            mime_type=mime,
            sha256=hashlib.sha256(content).hexdigest(),
            width=width,
            height=height,
        )

    @staticmethod
    def _decode_standard_qr(image: Any) -> tuple[Any, str] | None:
        detector = cv2.QRCodeDetector()
        decoded, points, _ = detector.detectAndDecode(image)
        if points is None or not decoded:
            return None
        points = points.reshape(-1, 2)
        x0 = max(0, int(points[:, 0].min()) - 12)
        y0 = max(0, int(points[:, 1].min()) - 12)
        x1 = min(image.shape[1], int(points[:, 0].max()) + 13)
        y1 = min(image.shape[0], int(points[:, 1].max()) + 13)
        crop = image[y0:y1, x0:x1]
        if crop.size == 0:
            return None
        return crop, decoded.strip()

    def _store(self, article_id: int, digest: str, extension: str, content: bytes) -> str:
        article_dir = self.media_root / str(article_id)
        article_dir.mkdir(parents=True, exist_ok=True)
        target = article_dir / f"{digest}{extension}"
        if not target.exists():
            target.write_bytes(content)
        return target.relative_to(self.media_root).as_posix()
