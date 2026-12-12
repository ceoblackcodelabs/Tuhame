"""Browser hardening headers Django doesn't set itself."""


class SecurityHeadersMiddleware:
    # Scripts/styles are still inline and CDN-hosted across the templates, so
    # this policy sticks to the directives that are safe to enforce today.
    CSP = "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"

    # Account, money and ID pages must never be indexed, even if linked.
    PRIVATE = (
        '/admin/', '/dashboard/', '/analytics/', '/clients/', '/report/', '/contracts/', '/payments/',
        '/settings/', '/my-home/', '/users/my-profile/', '/users/qr/', '/users/profile/',
        '/users/password-reset/', '/users/verify-email/', '/api/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault('Content-Security-Policy', self.CSP)
        response.setdefault('Permissions-Policy', 'camera=(), microphone=(), payment=(), geolocation=(self)')
        if request.path.startswith(self.PRIVATE):
            response.setdefault('X-Robots-Tag', 'noindex, nofollow')
        return response
