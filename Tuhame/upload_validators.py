"""
Shared upload validators.

Each model field below only had client-side `accept="image/*"` (or nothing
at all) — that's a hint for the file picker, not an actual limit, so a
5 MB PNG or a renamed .exe would sail straight through and land in
MEDIA_ROOT. These add real server-side limits: a size cap per scenario and
a content-type/extension allowlist, so bad uploads get a clean form error
instead of quietly bloating storage or the page.
"""
from django.core.exceptions import ValidationError
from django.template.defaultfilters import filesizeformat
from PIL import Image

IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.gif')
DOCUMENT_EXTENSIONS = ('.pdf', '.jpg', '.jpeg', '.png')
VIDEO_EXTENSIONS = ('.mp4', '.webm', '.mov', '.m4v')
MAX_PIXELS = 50_000_000


def _validate(f, max_size, extensions, kind):
    ext = ('.' + f.name.rsplit('.', 1)[-1].lower()) if '.' in f.name else ''
    if ext not in extensions:
        raise ValidationError(
            f"Unsupported {kind} type '{ext or '(none)'}'. Allowed: {', '.join(extensions)}"
        )
    if f.size > max_size:
        raise ValidationError(
            f"File too large ({filesizeformat(f.size)}). Max size is {filesizeformat(max_size)}."
        )
    if kind != 'video' and not _already_stored(f):
        _check_content(f, ext)


def _already_stored(f):
    return getattr(f, '_committed', False)


def _check_content(f, ext):
    """The bytes must match the name: a script renamed to .jpg is refused."""
    try:
        f.seek(0)
        if ext == '.pdf':
            if f.read(5) != b'%PDF-':
                raise ValidationError('That file is not a real PDF.')
        else:
            with Image.open(f) as img:
                if img.format not in ('JPEG', 'PNG', 'WEBP', 'GIF', 'MPO'):
                    raise ValidationError('That file is not a supported image.')
                if img.width * img.height > MAX_PIXELS:
                    raise ValidationError('That image is too large. Use one under 50 megapixels.')
                img.verify()
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('That file is damaged or is not what its name says.')
    finally:
        f.seek(0)


def validate_profile_picture(f):
    _validate(f, max_size=5 * 1024 * 1024, extensions=IMAGE_EXTENSIONS, kind='image')


def validate_property_image(f):
    _validate(f, max_size=8 * 1024 * 1024, extensions=IMAGE_EXTENSIONS, kind='image')


def validate_signature_image(f):
    _validate(f, max_size=2 * 1024 * 1024, extensions=IMAGE_EXTENSIONS, kind='image')


def validate_partner_logo(f):
    _validate(f, max_size=2 * 1024 * 1024, extensions=IMAGE_EXTENSIONS, kind='image')


def validate_hero_image(f):
    _validate(f, max_size=8 * 1024 * 1024, extensions=IMAGE_EXTENSIONS, kind='image')


def validate_hero_video(f):
    # Generous raw-upload cap — the video gets compressed down at save time
    # (see Tuhame/video_utils.py) so this just guards against something
    # wildly oversized landing in temp storage before that even runs.
    _validate(f, max_size=150 * 1024 * 1024, extensions=VIDEO_EXTENSIONS, kind='video')


def validate_document(f):
    _validate(f, max_size=10 * 1024 * 1024, extensions=DOCUMENT_EXTENSIONS, kind='document')
