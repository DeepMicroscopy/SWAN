from django.contrib.auth.models import Group
from django.db.models import Count, Max
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from app.models import User


class UserAdminSerializer(serializers.ModelSerializer):
    groups = serializers.PrimaryKeyRelatedField(many=True, queryset=Group.objects.all(), required=False)
    group_names = serializers.SerializerMethodField()
    password = serializers.CharField(write_only=True, required=False, allow_blank=False, min_length=6)
    classified = serializers.IntegerField(read_only=True, default=0)
    last_activity = serializers.DateTimeField(read_only=True, allow_null=True, default=None)

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "password", "is_active", "is_staff", "is_superuser", "groups", "group_names",
            "last_login", "date_joined", "classified", "last_activity",
        ]
        read_only_fields = ["last_login", "date_joined", "is_superuser"]

    @staticmethod
    def get_group_names(user: User) -> list[str]:
        return sorted(g.name for g in user.groups.all())

    def create(self, validated_data):
        groups = validated_data.pop("groups", [])
        password = validated_data.pop("password", None)
        user = User(**validated_data)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save()
        user.groups.set(groups)
        return user

    def update(self, instance, validated_data):
        groups = validated_data.pop("groups", None)
        password = validated_data.pop("password", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if password:
            instance.set_password(password)
        instance.save()
        if groups is not None:
            instance.groups.set(groups)
        return instance

    def validate(self, attrs):
        request = self.context.get("request")
        if self.instance is not None and request is not None and self.instance.pk == request.user.pk:
            if attrs.get("is_active") is False or attrs.get("is_staff") is False:
                raise serializers.ValidationError("You cannot remove your own access.")
        return attrs


@extend_schema(tags=['User'])
class UserViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                  mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """User management for staff. Users are never deleted (their answers stay attributable) - deactivate them instead."""
    queryset = (
        User.objects.prefetch_related("groups")
        .annotate(classified=Count("classificationuser"), last_activity=Max("classificationuser__date"))
        .order_by("username")
    )
    serializer_class = UserAdminSerializer
    permission_classes = [IsAdminUser]
    pagination_class = None

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(self.get_serializer(self.get_queryset().get(pk=user.pk)).data, status=status.HTTP_201_CREATED)
