"""Keep business logos small.

Owners often pick a photo straight off their phone (4-12 MB). A logo is shown at
most a few hundred pixels wide, so it is scaled down once on upload: the file on
disk, the nightly backup and every booking page that loads it stay light.
"""

import io
import os

from django.core.files.uploadedfile import InMemoryUploadedFile
from PIL import Image, ImageOps

MAX_SIDE = 512


def shrink_logo(upload):
    if not upload:
        return upload
    try:
        upload.seek(0)
        image = Image.open(upload)
        image = ImageOps.exif_transpose(image)
    except Exception:  # ImageField has already validated it; leave odd files alone
        upload.seek(0)
        return upload

    if max(image.size) <= MAX_SIDE and getattr(upload, 'size', 0) <= 300 * 1024:
        upload.seek(0)
        return upload

    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    has_alpha = image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info)
    out = io.BytesIO()
    if has_alpha:
        image.convert('RGBA').save(out, format='PNG', optimize=True)
        ext, content_type = 'png', 'image/png'
    else:
        image.convert('RGB').save(out, format='JPEG', quality=85, optimize=True)
        ext, content_type = 'jpg', 'image/jpeg'
    out.seek(0)
    stem = os.path.splitext(os.path.basename(upload.name or 'logo'))[0][:60] or 'logo'
    return InMemoryUploadedFile(
        out, 'business_logo', f'{stem}.{ext}', content_type, out.getbuffer().nbytes, None,
    )
