"""Validators for links a lister can put on their public pages."""
import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

AIRBNB_HOST = re.compile(r'(^|\.)(airbnb\.(com|[a-z]{2}|com\.[a-z]{2}|co\.[a-z]{2})|abnb\.me)$')


def validate_web_url(value):
    if urlsplit(value).scheme not in ('http', 'https'):
        raise ValidationError('Use a normal web link starting with https://')


def validate_airbnb_url(value):
    """Only real Airbnb addresses, so an 'Airbnb' button can't send a visitor elsewhere."""
    validate_web_url(value)
    if not AIRBNB_HOST.search(urlsplit(value).hostname or ''):
        raise ValidationError('Paste a link from airbnb.com, e.g. https://www.airbnb.com/rooms/12345')
