"""Public addresses for uploaded files (business logos, and any other photos owners add).

Files live under MEDIA_ROOT (the prod_media volume in Docker) and nginx serves them at
/media/. The browser loads them from the Vercel site, so the address must be absolute
and https. Behind Cloudflare Tunnel, ``request.build_absolute_uri`` depends on the
Host and X-Forwarded-Proto headers that reach Django; when VELORA_API_URL is set
(https://api.getvelora.co.ke) it is used instead, so every image address is the same
whichever way the request came in.
"""

from django.conf import settings
from rest_framework import serializers


def absolute_media_url(request, fieldfile):
    """The full https address of an uploaded file, or None when there is none."""
    if not fieldfile:
        return None
    try:
        path = fieldfile.url
    except ValueError:  # a field with no file
        return None
    if path.startswith(('http://', 'https://')):
        return path
    base = getattr(settings, 'VELORA_API_URL', '')
    if base:
        return f"{base.rstrip('/')}/{path.lstrip('/')}"
    if request is not None:
        return request.build_absolute_uri(path)
    return path


class MediaImageField(serializers.ImageField):
    """An ImageField that always answers with the file's public address."""

    def to_representation(self, value):
        return absolute_media_url(self.context.get('request'), value)
