"""Question images: check the upload, shrink it and store it as WebP."""

import uuid
from io import BytesIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF"}


def question_image_path(instance, filename):
    # Random names: no clashes, and nothing guessable from the answer
    return f"questions/{uuid.uuid4().hex}.webp"


def validate_question_image(file):
    limit = settings.QUESTION_IMAGE_MAX_UPLOAD_MB
    if file.size > limit * 1024 * 1024:
        raise ValidationError(f"Image is too large. Upload one under {limit} MB.")
    try:
        file.seek(0)
        with Image.open(file) as img:
            fmt = img.format
            img.verify()
    except (UnidentifiedImageError, OSError) as e:
        raise ValidationError("That file isn't a readable image.") from e
    finally:
        file.seek(0)
    if fmt not in ALLOWED_FORMATS:
        raise ValidationError("Use a JPG, PNG, WebP or GIF image.")


def optimise(file):
    """Return a ContentFile with the image upright, at most QUESTION_IMAGE_MAX_SIDE px
    on its longest side, re-encoded as WebP (also strips EXIF data such as GPS)."""
    file.seek(0)
    with Image.open(file) as img:
        img = ImageOps.exif_transpose(img)
        img.thumbnail((settings.QUESTION_IMAGE_MAX_SIDE, settings.QUESTION_IMAGE_MAX_SIDE), Image.LANCZOS)
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        img = img.convert("RGBA" if has_alpha else "RGB")
        out = BytesIO()
        img.save(out, "WEBP", quality=82, method=6)
    return ContentFile(out.getvalue(), name="image.webp")
