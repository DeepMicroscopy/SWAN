from django.contrib.auth.models import Group
from django.db.models import Count, Max, Min, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiTypes
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from app.models import ClassificationUser, Study, User
from app.views.export import get_queryset_users


class UserAdminSerializer(serializers.ModelSerializer):
    groups = serializers.PrimaryKeyRelatedField(many=True, queryset=Group.objects.all(), required=False)
    group_names = serializers.SerializerMethodField()
    password = serializers.CharField(write_only=True, required=False, allow_blank=False, min_length=6)
    classified = serializers.IntegerField(read_only=True, default=0)
    last_activity = serializers.DateTimeField(read_only=True, allow_null=True, default=None)

    class Meta:
        model = User
        fields = [
            "id", "username", "email", "password", "is_active", "is_staff", "groups", "group_names",
            "last_login", "date_joined", "classified", "last_activity",
        ]
        read_only_fields = ["last_login", "date_joined"]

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


class UserAnswerCountSerializer(serializers.Serializer):
    choice = serializers.CharField()
    label = serializers.CharField(allow_null=True)
    count = serializers.IntegerField()


class UserStudyResultSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    title = serializers.CharField()
    dataset = serializers.UUIDField()
    file_count = serializers.IntegerField()
    classified = serializers.IntegerField()
    complete = serializers.BooleanField()
    first_activity = serializers.DateTimeField(allow_null=True)
    last_activity = serializers.DateTimeField(allow_null=True)
    answers = UserAnswerCountSerializer(many=True)


class UserResultsSerializer(serializers.Serializer):
    user = serializers.UUIDField()
    username = serializers.CharField()
    studies = UserStudyResultSerializer(many=True)


class UserAnswerSerializer(serializers.Serializer):
    index = serializers.IntegerField(help_text="Position in this user's shuffled order of the study.")
    file = serializers.CharField()
    dataset_index = serializers.IntegerField(allow_null=True, help_text="Index in the dataset (for the dataset entry endpoint).")
    choice = serializers.CharField()
    label = serializers.CharField(allow_null=True)
    date = serializers.DateTimeField()


class UserAnswerPageSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    dataset = serializers.UUIDField()
    total = serializers.IntegerField()
    offset = serializers.IntegerField()
    limit = serializers.IntegerField()
    answers = UserAnswerSerializer(many=True)


MAX_PAGE = 500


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

    @extend_schema(request=None, responses=UserResultsSerializer)
    @action(detail=True, methods=["get"])
    def results(self, request, pk=None):
        """Every study this user has answered (or that is open to their groups) with progress and answer distribution.

        Only the latest answer per image counts, as in the export."""
        user = get_object_or_404(User.objects.all(), pk=pk)

        answered = {
            row["study"]: row for row in
            ClassificationUser.objects.filter(user=user).values("study")
            .annotate(first=Min("date"), last=Max("date"))
        }
        studies = Study.objects.filter(
            Q(pk__in=answered.keys()) | Q(group__in=user.groups.all())
        ).select_related("dataset", "ui").order_by("-pub_date").distinct()

        result = []
        for study in studies:
            latest = get_queryset_users(study.id).filter(user=user)
            counts = {row["choice"]: row["n"] for row in latest.values("choice").annotate(n=Count("id"))}
            labels = study.ui.labels or {}
            file_count = study.dataset.file_count or 0
            classified = sum(counts.values())
            result.append({
                "study": study.id, "title": study.title, "dataset": study.dataset_id, "file_count": file_count,
                "classified": classified, "complete": file_count > 0 and classified >= file_count,
                "first_activity": answered.get(study.id, {}).get("first"),
                "last_activity": answered.get(study.id, {}).get("last"),
                "answers": [
                    {"choice": c, "label": (labels.get(c) or {}).get("text"), "count": n}
                    for c, n in sorted(counts.items())
                ],
            })
        return Response(UserResultsSerializer({"user": user.id, "username": user.username, "studies": result}).data)

    @extend_schema(
        operation_id="v1_users_results_answers_list",
        parameters=[
            OpenApiParameter("study", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("offset", int, description="First answer of the page. Default 0."),
            OpenApiParameter("limit", int, description=f"Page size, at most {MAX_PAGE}. Default 100."),
            OpenApiParameter("choice", str, enum=["left", "right", "up", "down"], description="Only this answer."),
        ],
        responses=UserAnswerPageSerializer,
    )
    @action(detail=True, methods=["get"], url_path="results/(?P<study>[0-9a-f-]{36})")
    def answers(self, request, pk=None, study=None):
        """The user's individual (latest) answers in a study, in the order they saw the images."""
        user = get_object_or_404(User.objects.all(), pk=pk)
        study = get_object_or_404(Study.objects.select_related("dataset", "ui"), pk=study)
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            limit = min(MAX_PAGE, max(1, int(request.query_params.get("limit", 100))))
        except ValueError:
            return Response({"detail": "offset and limit must be integers"}, status=status.HTTP_400_BAD_REQUEST)

        rows = get_queryset_users(study.id).filter(user=user)
        choice = request.query_params.get("choice")
        if choice:
            if choice not in ("left", "right", "up", "down"):
                return Response({"detail": "choice must be left, right, up or down"}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(choice=choice)
        rows = rows.order_by("index")

        labels = study.ui.labels or {}
        position = {name: i for i, name in enumerate(study.dataset.file_list or [])}
        page = [
            {
                "index": r.index, "file": r.file, "dataset_index": position.get(r.file), "choice": r.choice,
                "label": (labels.get(r.choice) or {}).get("text"), "date": r.date,
            }
            for r in rows[offset:offset + limit]
        ]
        return Response(UserAnswerPageSerializer({
            "study": study.id, "dataset": study.dataset_id, "total": rows.count(),
            "offset": offset, "limit": limit, "answers": page,
        }).data)
