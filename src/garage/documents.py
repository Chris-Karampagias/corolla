"""Scans of documents, made ready before they are stored."""

import mimetypes
from io import BytesIO
from pathlib import PurePath

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

from .models import Document, DocumentFile

MAX_SIDE_PX = 2400
JPEG_QUALITY = 85


def prepared(data: bytes, filename: str, rotate: int = 0) -> ContentFile:
    """A photo becomes an upright JPEG of at most MAX_SIDE_PX, without its
    metadata (where and with what it was taken). `rotate` turns it further,
    in degrees counter-clockwise. Other files (PDF) stay as they are."""
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if not content_type.startswith("image/"):
        content = ContentFile(data, name=filename)
        if content_type == "text/plain":
            content_type += "; charset=utf-8"  # else a browser reads Greek as Latin-1
        content.content_type = content_type
        return content
    image = ImageOps.exif_transpose(Image.open(BytesIO(data)))
    if rotate:
        image = image.rotate(rotate, expand=True)
    image = image.convert("RGB")
    image.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX))
    out = BytesIO()
    image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    content = ContentFile(out.getvalue(), name=f"{PurePath(filename).stem}.jpg")
    content.content_type = "image/jpeg"
    return content


def attach(document: Document, content: ContentFile, position: int, original_name: str = "") -> DocumentFile:
    page = DocumentFile(
        document=document,
        position=position,
        content_type=content.content_type,
        size=content.size,
        original_name=original_name,
    )
    page.file.save(content.name, content, save=False)
    page.save()
    return page
