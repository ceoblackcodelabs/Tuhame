from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def paragraphs(value):
    """Like Django's `linebreaks`, but every line break starts a new
    paragraph - not just a blank line. Listing descriptions (especially ones
    pulled in from other sites) often list amenities one per line with no
    blank line between them; `linebreaks` squashes all of that into one wall
    of text joined by <br>s. This reads as a proper stack of paragraphs."""
    if not value:
        return ''
    lines = [escape(line.strip()) for line in str(value).splitlines() if line.strip()]
    return mark_safe(''.join(f'<p>{line}</p>' for line in lines))
