from django.http import JsonResponse

from app.views.auth import IMPERSONATOR_KEY

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# the ways out of an impersonated session
ALLOWED_WRITES = ("/v1/auth/impersonate/stop/", "/v1/auth/logout/")


class ImpersonationReadOnlyMiddleware:
    """While a staff user looks at the app as somebody else, nothing may be written in that user's name.

    Without this, swiping through a study as a reviewer would store answers as that reviewer."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.method not in SAFE_METHODS
            and request.path not in ALLOWED_WRITES
            and request.user.is_authenticated
            and request.session.get(IMPERSONATOR_KEY)
        ):
            return JsonResponse(
                {"detail": "Read-only while viewing as another user."},
                status=403,
            )
        return self.get_response(request)
