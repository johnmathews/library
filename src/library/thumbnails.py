"""First-page thumbnail rendering: WebP, ~480 px wide, in the derived dir.

PDFs render their first page via pypdfium2; images load via Pillow (HEIC
through the derived ``converted.jpg`` written at ingest, so no HEIF decode
is needed here). Plain text has no visual — ``render_thumbnail`` returns
``None`` and no artifact is written.

Thumbnail presence is marked purely by the existence of ``thumb.webp`` in
the document's derived directory (no database column).

Also the picture a push notification carries (``library.notifications``):
the first page as JPEG bytes, larger than the thumbnail and never stored.
"""

import math
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps

from library.images import CONVERTED_JPEG_NAME, HEIC_MIME_TYPES

THUMBNAIL_NAME: str = "thumb.webp"
THUMBNAIL_WIDTH: int = 480
WEBP_QUALITY: int = 80

#: A push image is legible full screen on a phone at this width. With the
#: height cap below it stays far under Pushover's 5 MB attachment limit.
PUSH_IMAGE_WIDTH: int = 1000
#: A long receipt keeps its top: at most this many times its width.
PUSH_IMAGE_MAX_ASPECT: int = 2
PUSH_IMAGE_QUALITY: int = 80

#: The most pixels a PDF page is drawn at. A sheet of paper stays far below
#: it; a page a few points wide, scaled up to the target width, would not.
MAX_RENDER_PIXELS: int = 40_000_000
#: The longest side of a drawn page, WebP's own limit. Needed beside the pixel
#: count: a side under one pixel is still drawn one pixel wide.
MAX_RENDER_SIDE: int = 16_383

# Types Pillow opens directly from the original file.
PILLOW_MIME_TYPES: frozenset[str] = frozenset({"image/jpeg", "image/png", "image/tiff"})


def render_thumbnail(mime_type: str, original: Path, derived: Path) -> Path | None:
    """Write ``thumb.webp`` into ``derived``; ``None`` for types with no visual."""
    image = _first_page(mime_type, original, derived, THUMBNAIL_WIDTH)
    if image is None:
        return None
    target = derived / THUMBNAIL_NAME
    _write_webp(image, target)
    return target


def render_first_page_jpeg(mime_type: str, original: Path, derived: Path) -> bytes | None:
    """The first page as a JPEG for a push; ``None`` for types with no visual.

    Rendered from the original and not stored: the pipeline's completion push
    goes out before the separate thumbnail job has run.
    """
    image = _first_page(
        mime_type, original, derived, PUSH_IMAGE_WIDTH, max_aspect=PUSH_IMAGE_MAX_ASPECT
    )
    return None if image is None else _jpeg_bytes(image)


def stored_thumbnail_jpeg(derived: Path) -> bytes | None:
    """The stored thumbnail as a JPEG for a push; ``None`` if there is none."""
    thumbnail = derived / THUMBNAIL_NAME
    if not thumbnail.is_file():
        return None
    return _jpeg_bytes(Image.open(thumbnail))


def _first_page(
    mime_type: str, original: Path, derived: Path, width: int, *, max_aspect: int | None = None
) -> Image.Image | None:
    """The first page as an image.

    A PDF is rasterized at about ``width``, and only its top when it is taller
    than ``max_aspect`` times its width.
    """
    if mime_type == "application/pdf":
        return _render_pdf_first_page(original, width, max_aspect)
    if mime_type in HEIC_MIME_TYPES:
        return Image.open(derived / CONVERTED_JPEG_NAME)
    if mime_type in PILLOW_MIME_TYPES:
        return Image.open(original)
    return None


def _render_pdf_first_page(pdf_path: Path, width: int, max_aspect: int | None) -> Image.Image:
    """Rasterize page 1 at a scale that lands close to the target width.

    Cropped and scaled before drawing, so an odd page size cannot ask for an
    unbounded bitmap.
    """
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        page = document[0]
        width_pt, height_pt = page.get_size()
        kept_pt = height_pt if max_aspect is None else min(height_pt, width_pt * max_aspect)
        scale = width / width_pt if width_pt else 1.0
        if (area := width_pt * kept_pt) > 0:
            scale = min(
                scale,
                math.sqrt(MAX_RENDER_PIXELS / area),
                MAX_RENDER_SIDE / max(width_pt, kept_pt),
            )
        return page.render(scale=scale, crop=(0, height_pt - kept_pt, 0, 0)).to_pil()
    finally:
        document.close()


def _write_webp(image: Image.Image, target: Path) -> None:
    """Downscale to at most THUMBNAIL_WIDTH wide (never upscale) and save WebP."""
    upright = ImageOps.exif_transpose(image) or image
    if upright.mode not in ("RGB", "RGBA", "L"):
        upright = upright.convert("RGB")
    _at_most_wide(upright, THUMBNAIL_WIDTH).save(
        target, format="WEBP", quality=WEBP_QUALITY, method=4
    )


def _at_most_wide(image: Image.Image, width: int) -> Image.Image:
    """``image`` downscaled to ``width``; never upscaled."""
    if image.width <= width:
        return image
    height = max(1, round(image.height * width / image.width))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def _jpeg_bytes(image: Image.Image) -> bytes:
    """Encode for a push: upright, on white, the top of a very long page."""
    upright = ImageOps.exif_transpose(image) or image
    tallest = upright.width * PUSH_IMAGE_MAX_ASPECT
    if upright.height > tallest:
        upright = upright.crop((0, 0, upright.width, tallest))
    if upright.mode not in ("RGB", "RGBA", "L"):
        upright = upright.convert("RGBA")
    page = _at_most_wide(upright, PUSH_IMAGE_WIDTH).convert("RGBA")
    flat = Image.new("RGB", page.size, "white")
    flat.paste(page, mask=page)
    buffer = BytesIO()
    flat.save(buffer, format="JPEG", quality=PUSH_IMAGE_QUALITY)
    return buffer.getvalue()
