"""Browser hardening headers Django doesn't set itself."""


class SecurityHeadersMiddleware:
    # Scripts/styles are still inline and CDN-hosted across the templates, so
    # this policy sticks to the directives that are safe to enforce today.
    CSP = "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault('Content-Security-Policy', self.CSP)
        response.setdefault('Permissions-Policy', 'camera=(), microphone=(), payment=(), geolocation=(self)')
        return response
