"""Make work photos light enough for a booking page opened on mobile data.

Owners upload straight from their phone camera (4-12 MB, 4000px+). Each upload is
re-encoded into two JPEGs: a large one (longest side 1600px) for the full-screen
view and a thumbnail (640px) for the grid. Re-encoding also strips EXIF, so a
photo taken at home never publishes where home is.
"""

import io
import os

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

LARGE_SIDE = 1600
THUMB_SIDE = 640
# Phones send big files; the browser shrinks them first, this is the hard stop.
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


class BadPhoto(ValueError):
    pass


def _jpeg(image, side, quality):
    copy = image.copy()
    copy.thumbnail((side, side), Image.LANCZOS)
    out = io.BytesIO()
    copy.save(out, format='JPEG', quality=quality, optimize=True, progressive=True)
    return out.getvalue(), copy.size


def prepare_work_photo(upload):
    """Return (large ContentFile, thumb ContentFile, width, height) for an upload."""
    if getattr(upload, 'size', 0) > MAX_UPLOAD_BYTES:
        raise BadPhoto('This photo is over 15 MB. Pick a smaller one.')
    try:
        upload.seek(0)
        image = Image.open(upload)
        image.load()
        image = ImageOps.exif_transpose(image)
    except Exception as exc:
        raise BadPhoto('This file is not a photo we can read. Use a JPG, PNG or WebP.') from exc

    # Transparent PNGs go on white, the colour of the cards they sit in.
    if image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info):
        rgba = image.convert('RGBA')
        flat = Image.new('RGB', rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[-1])
        image = flat
    else:
        image = image.convert('RGB')

    large, (width, height) = _jpeg(image, LARGE_SIDE, 82)
    thumb, _ = _jpeg(image, THUMB_SIDE, 78)
    stem = os.path.splitext(os.path.basename(getattr(upload, 'name', '') or 'work'))[0][:50] or 'work'
    return ContentFile(large, name=f'{stem}.jpg'), ContentFile(thumb, name=f'{stem}-thumb.jpg'), width, height
