import logging

from django.contrib.auth import authenticate, login, logout
from django.views.decorators.csrf import ensure_csrf_cookie
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from rest_framework.response import Response

from app.models import User
from app.views.util import ErrorSerializer

logger = logging.getLogger(__name__)

# session key holding the id of the staff user who is looking at the app as somebody else
IMPERSONATOR_KEY = "impersonator"
MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"


def _login_as(request, user: User, impersonator: User | None = None):
    """Switch the session to `user` without touching their last_login (looking is not logging in)."""
    last_login = user.last_login
    login(request, user, backend=MODEL_BACKEND)  # starts a fresh session when the user changes
    User.objects.filter(pk=user.pk).update(last_login=last_login)
    if impersonator is not None:
        request.session[IMPERSONATOR_KEY] = str(impersonator.pk)


class StatusSerializer(serializers.Serializer):
    authenticated = serializers.BooleanField()
    username = serializers.CharField()
    staff = serializers.BooleanField()
    impersonator = serializers.CharField(
        allow_null=True,
        help_text="Username of the staff user who is looking at the app as this user, otherwise null. "
                  "While set, everything except stopping and logging out is read-only.",
    )


class InfoRequestSerializer(serializers.Serializer):
    intro_general = serializers.IntegerField(required=False)
    intro_swiping = serializers.IntegerField(required=False)


class InfoResponseSerializer(serializers.Serializer):
    intro_general = serializers.IntegerField()
    intro_swiping = serializers.IntegerField()


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=True)
    password = serializers.CharField(required=True, write_only=True)


class ImpersonateSerializer(serializers.Serializer):
    user = serializers.UUIDField(help_text="An active user who is not staff.")


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


@extend_schema(tags=['Auth'])
class AuthViewSet(viewsets.ViewSet):
    permission_classes = [AllowAny]

    def get_permissions(self):
        if self.action == "status" or self.action == "login" or self.action == "info":
            return [AllowAny()]
        elif self.action == "impersonate":
            return [IsAdminUser()]
        else:
            return [IsAuthenticated()]

    @staticmethod
    def _impersonator_name(request):
        if not request.user.is_authenticated:
            return None
        impersonator_id = request.session.get(IMPERSONATOR_KEY)
        if not impersonator_id:
            return None
        return User.objects.filter(pk=impersonator_id).values_list("username", flat=True).first()

    @extend_schema(request=None, responses=StatusSerializer)
    @action(detail=False, methods=['get'])
    def status(self, request):
        serializer = StatusSerializer({
            "authenticated": request.user.is_authenticated,
            "username": request.user.username if request.user.is_authenticated else None,
            "staff": request.user.is_staff,
            "impersonator": self._impersonator_name(request),
        })

        response = Response(serializer.data)
        # noinspection PyProtectedMember
        ensure_csrf_cookie(lambda r: response)(request._request)
        return response

    @extend_schema(request=LoginSerializer, responses={
        200: DetailSerializer,
        401: ErrorSerializer,
    })
    @action(detail=False, methods=['post'])
    def login(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user = authenticate(
            request,
            username=serializer.validated_data['username'],
            password=serializer.validated_data['password']
        )
        if user is None:
            return Response({"detail": "Invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED)

        login(request, user)

        return Response({"detail": "Logged in successfully"})

    @extend_schema(request=ImpersonateSerializer, responses={
        200: DetailSerializer,
        400: ErrorSerializer,
        403: ErrorSerializer,
        404: ErrorSerializer,
    })
    @action(detail=False, methods=['post'])
    def impersonate(self, request):
        """Look at the app as another user (staff only).

        Only active users who are not staff can be impersonated, so this never gives more access than the staff user
        already has. The session is read-only while it lasts - nothing is classified or changed in the user's name.
        End it with `impersonate/stop/`."""
        # normally unreachable (the impersonated user is not staff, so the permission check refuses first)
        if request.session.get(IMPERSONATOR_KEY):
            return Response({"detail": "Already viewing as another user - stop that first."}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ImpersonateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        target = User.objects.filter(pk=serializer.validated_data["user"]).first()
        if target is None:
            return Response({"detail": "No such user."}, status=status.HTTP_404_NOT_FOUND)
        if target.pk == request.user.pk:
            return Response({"detail": "That is you."}, status=status.HTTP_400_BAD_REQUEST)
        if not target.is_active:
            return Response({"detail": "The user is inactive."}, status=status.HTTP_400_BAD_REQUEST)
        if target.is_staff or target.is_superuser:
            why = "staff" if target.is_staff else "a superuser"
            return Response({"detail": f"{target.username} is {why} and cannot be impersonated."}, status=status.HTTP_403_FORBIDDEN)

        admin = request.user
        _login_as(request, target, impersonator=admin)
        logger.info("impersonation started: %s (%s) views as %s (%s)", admin.username, admin.pk, target.username, target.pk)
        return Response({"detail": f"Viewing as {target.username}"})

    @extend_schema(request=None, responses={200: DetailSerializer, 400: ErrorSerializer, 403: ErrorSerializer})
    @action(detail=False, methods=['post'], url_path="impersonate/stop")
    def impersonate_stop(self, request):
        """Go back to the staff user's own session."""
        impersonator_id = request.session.get(IMPERSONATOR_KEY)
        if not impersonator_id:
            return Response({"detail": "Not viewing as another user."}, status=status.HTTP_400_BAD_REQUEST)

        target = request.user
        admin = User.objects.filter(pk=impersonator_id, is_active=True, is_staff=True).first()
        if admin is None:
            # the staff user lost their access in the meantime: do not hand the session back
            logout(request)
            return Response({"detail": "The original user is no longer allowed to do this."}, status=status.HTTP_403_FORBIDDEN)

        _login_as(request, admin)
        logger.info("impersonation stopped: %s (%s) stopped viewing as %s (%s)", admin.username, admin.pk, target.username, target.pk)
        return Response({"detail": "Back to your own account"})

    @extend_schema(request=None, responses=DetailSerializer)
    @action(detail=False, methods=['post'])
    def logout(self, request):
        logout(request)

        return Response({"detail": "Logged out successfully"})

    @extend_schema(request=InfoRequestSerializer, responses=InfoResponseSerializer)
    @action(detail=False, methods=['get', 'post'])
    def info(self, request):
        if request.user.is_authenticated and request.method == 'POST':
            serializer = InfoRequestSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)

            if "intro_general" in serializer.validated_data:
                request.user.intro_general = serializer.validated_data["intro_general"]

            if "intro_swiping" in serializer.validated_data:
                request.user.intro_swiping = serializer.validated_data["intro_swiping"]

            request.user.save()

        serializer = InfoResponseSerializer({
            "intro_general": request.user.intro_general if request.user.is_authenticated else 0,
            "intro_swiping": request.user.intro_swiping if request.user.is_authenticated else 0,
        })

        return Response(serializer.data)
