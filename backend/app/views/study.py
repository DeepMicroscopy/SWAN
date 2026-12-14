import datetime
import os
import uuid

import magic
from django.contrib.auth.models import Group
from django.db.models import Count, Max, Q
from django.http.response import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiTypes
from rest_framework import serializers, viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAdminUser
from rest_framework.response import Response

from app import util
from app.models import Study, ClassificationAnonymous, ClassificationUser, Dataset, Ui, Solution, User
from app.views.export import get_queryset_users, get_queryset_anonymous
from app.views.util import study_queryset_for_request, session_for_request
from swan import settings


def get_index_for_request(request, study):
    if request.user.is_authenticated:
        result = ClassificationUser.objects.filter(
            study=study,
            user=request.user,
        ).order_by("-index").first()
    else:
        result = ClassificationAnonymous.objects.filter(
            study=study,
            session=session_for_request(request),
        ).order_by("-index").first()

    if result is None:
        return 0
    else:
        return result.index + 1


def get_answered_for_request(request, study) -> set[int]:
    """The indices of the images the requester has an answer for."""
    if request.user.is_authenticated:
        queryset = ClassificationUser.objects.filter(study=study, user=request.user)
    else:
        queryset = ClassificationAnonymous.objects.filter(study=study, session=session_for_request(request))
    return set(queryset.values_list("index", flat=True))


def skipped_indices(answered: set[int]) -> list[int]:
    """Images before the furthest answered one that have no answer: they were swiped past without being stored."""
    position = max(answered) + 1 if answered else 0
    return [i for i in range(position) if i not in answered]


def get_postponed_for_request(request, study, direction):
    if request.user.is_authenticated:
        queryset = get_queryset_users(study).filter(user=request.user)
    else:
        queryset = get_queryset_anonymous(study).filter(session=session_for_request(request))

    queryset = queryset.filter(choice=direction)

    return queryset.order_by("index").values_list("index", flat=True)


class UiDirectionSerializer(serializers.Serializer):
    text = serializers.CharField(allow_null=True)
    color = serializers.CharField(allow_null=True)
    icon = serializers.CharField(allow_null=True)


class UiLabelSerializer(serializers.Serializer):
    left = UiDirectionSerializer(allow_null=True)
    right = UiDirectionSerializer(allow_null=True)
    up = UiDirectionSerializer(allow_null=True)
    down = UiDirectionSerializer(allow_null=True)


class UiSerializer(serializers.HyperlinkedModelSerializer):
    labels = UiLabelSerializer()

    class Meta:
        model = Ui
        fields = ["title", "labels", "postpone", "pixelated", "default_scale"]


class SolutionConfigSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Solution
        fields = ["label_current", "label_proof", "css_row", "css_column"]


class StudyListSerializer(serializers.HyperlinkedModelSerializer):
    educational = serializers.SerializerMethodField()
    length = serializers.IntegerField(source="dataset.file_count")
    index = serializers.SerializerMethodField()
    answered = serializers.SerializerMethodField(help_text="Images with a stored answer. `index` is only where the swiping stopped, so it can be larger.")

    @staticmethod
    def get_educational(study: Study) -> bool:
        return hasattr(study, "solution")

    def get_index(self, study: Study) -> int:
        request = self.context.get("request")
        return get_index_for_request(request, study.id)

    def get_answered(self, study: Study) -> int:
        return len(get_answered_for_request(self.context.get("request"), study.id))

    class Meta:
        model = Study
        fields = ["id", "title", "description", "image", "pub_date", "end_date", "educational", "length", "index", "answered"]

class StudySerializer(StudyListSerializer):
    solution = SolutionConfigSerializer(allow_null=True)
    ui = UiSerializer()

    class Meta(StudyListSerializer.Meta):
        fields = StudyListSerializer.Meta.fields + ["solution", "ui"]

class PostponedSerializer(serializers.Serializer):
    images = serializers.ListField(child=serializers.IntegerField())


class StudyCreateSerializer(serializers.ModelSerializer):
    dataset = serializers.PrimaryKeyRelatedField(queryset=Dataset.objects.all())
    ui = serializers.PrimaryKeyRelatedField(queryset=Ui.objects.all())
    group = serializers.PrimaryKeyRelatedField(queryset=Group.objects.all(), allow_null=True, required=False)

    class Meta:
        model = Study
        fields = ["id", "title", "description", "pub_date", "end_date", "group", "anonymous", "dataset", "ui"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        if attrs["end_date"] <= attrs["pub_date"]:
            raise serializers.ValidationError("end_date must be after pub_date")
        return attrs


class AnswerCountSerializer(serializers.Serializer):
    choice = serializers.CharField()
    label = serializers.CharField(allow_null=True)
    count = serializers.IntegerField()


class ReviewerProgressSerializer(serializers.Serializer):
    user = serializers.UUIDField(allow_null=True)
    username = serializers.CharField()
    classified = serializers.IntegerField()
    complete = serializers.BooleanField()
    last_activity = serializers.DateTimeField(allow_null=True)
    position = serializers.IntegerField(help_text="Where the reviewer's swiping stopped: the furthest image answered, plus one. This is what the swipe view shows as progress.")
    skipped = serializers.IntegerField(help_text="Images before `position` that have no answer (swiped past without being stored). They are not part of `classified`.")
    answers = AnswerCountSerializer(many=True, help_text="How this reviewer's (latest) answers are distributed.")


class StudyAnswerSerializer(serializers.Serializer):
    user = serializers.UUIDField(allow_null=True)
    username = serializers.CharField()
    index = serializers.IntegerField(help_text="Position in this reviewer's shuffled order of the study.")
    file = serializers.CharField()
    dataset_index = serializers.IntegerField(allow_null=True, help_text="Index in the dataset (for the dataset entry endpoint).")
    choice = serializers.CharField()
    label = serializers.CharField(allow_null=True)
    date = serializers.DateTimeField()


class StudyAnswerPageSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    dataset = serializers.UUIDField()
    total = serializers.IntegerField()
    offset = serializers.IntegerField()
    limit = serializers.IntegerField()
    answers = StudyAnswerSerializer(many=True)


class UnansweredImageSerializer(serializers.Serializer):
    index = serializers.IntegerField(help_text="Position in this reviewer's shuffled order of the study.")
    file = serializers.CharField()
    dataset_index = serializers.IntegerField(allow_null=True, help_text="Index in the dataset (for the dataset entry endpoint).")
    skipped = serializers.BooleanField(help_text="Before the reviewer's position: swiped past, but nothing stored.")


class UnansweredPageSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    dataset = serializers.UUIDField()
    user = serializers.UUIDField()
    position = serializers.IntegerField()
    total = serializers.IntegerField()
    offset = serializers.IntegerField()
    limit = serializers.IntegerField()
    images = UnansweredImageSerializer(many=True)


MAX_PAGE = 500


class StudyProgressSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    title = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    group = serializers.CharField(allow_null=True)
    pub_date = serializers.DateTimeField()
    end_date = serializers.DateTimeField()
    anonymous = serializers.BooleanField()
    dataset_title = serializers.CharField()
    file_count = serializers.IntegerField()
    reviewers = ReviewerProgressSerializer(many=True)
    complete_reviewers = serializers.IntegerField()
    answers = AnswerCountSerializer(many=True)


def study_progress(study: Study) -> dict:
    """Per reviewer: images classified (latest answers only count once), plus how the answers are distributed."""
    file_count = study.dataset.file_count or 0

    rows = (
        ClassificationUser.objects.filter(study=study)
        .values("user", "user__username")
        .annotate(classified=Count("index", distinct=True), last_activity=Max("date"), top=Max("index"))
    )
    reviewers = {
        row["user"]: {
            "user": row["user"], "username": row["user__username"] or "(deleted user)",
            "classified": row["classified"], "last_activity": row["last_activity"],
            "position": row["top"] + 1,
        }
        for row in rows
    }
    if study.group is not None:
        for member in study.group.user_set.all():
            reviewers.setdefault(member.id, {
                "user": member.id, "username": member.username, "classified": 0, "last_activity": None, "position": 0,
            })

    labels = study.ui.labels or {}

    per_reviewer: dict = {}
    for row in get_queryset_users(study.id).values("user", "choice").annotate(n=Count("id")).order_by("choice"):
        per_reviewer.setdefault(row["user"], []).append({
            "choice": row["choice"], "label": (labels.get(row["choice"]) or {}).get("text"), "count": row["n"],
        })

    result = sorted(reviewers.values(), key=lambda r: r["username"])
    for r in result:
        r["complete"] = file_count > 0 and r["classified"] >= file_count
        r["answers"] = per_reviewer.get(r["user"], [])
        r["skipped"] = max(0, r["position"] - r["classified"])

    answers = [
        {
            "choice": row["choice"],
            "label": (labels.get(row["choice"]) or {}).get("text"),
            "count": row["n"],
        }
        for row in get_queryset_users(study.id).values("choice").annotate(n=Count("id")).order_by("choice")
    ]

    return {
        "study": study.id,
        "title": study.title,
        "description": study.description,
        "group": study.group.name if study.group else None,
        "pub_date": study.pub_date,
        "end_date": study.end_date,
        "anonymous": study.anonymous,
        "dataset_title": study.dataset.title,
        "file_count": file_count,
        "reviewers": result,
        "complete_reviewers": sum(1 for r in result if r["complete"]),
        "answers": answers,
    }


@extend_schema(tags=['Study'])
class StudyViewSet(viewsets.GenericViewSet):
    queryset = Study.objects.all()

    def get_permissions(self):
        if self.action in ("retrieve", "entry", "postponed", "skipped"):
            return [AllowAny()]
        elif self.action == "list":
            return [IsAuthenticated()]
        else:
            return [IsAdminUser()]

    def get_serializer(self, context):
        if self.action == "postponed":
            return PostponedSerializer
        elif self.action == "list":
            return StudyListSerializer
        else:
            return StudySerializer

    @staticmethod
    def list(request):
        now = datetime.datetime.now(datetime.timezone.utc)
        queryset = Study.objects.filter(
            Q(pub_date__lte=now, end_date__gt=now) & (
                    Q(group__in=util.groups(request))
                    | Q(group__isnull=True)
                    | Q(anonymous=True)
            )
        )

        serializer = StudyListSerializer(queryset, many=True, context={"request": request})
        return Response(serializer.data)

    @staticmethod
    def retrieve(request, pk=None):
        if request.user.is_anonymous and not util.check_tag(pk, request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        queryset = study_queryset_for_request(request)
        study = get_object_or_404(queryset, pk=pk)

        serializer = StudySerializer(study, context={"request": request})
        return Response(serializer.data)

    @extend_schema(
        operation_id="v1_studies_retrieve_entry",
        responses=OpenApiTypes.BINARY,
        description="The file at the index of the dataset based on the user"
    )
    @action(detail=True, url_path="(?P<index>[0-9]+)", renderer_classes=[util.FileRenderer])
    def entry(self, request, pk=None, index=None):
        if request.user.is_anonymous and not util.check_tag(pk, request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        queryset = study_queryset_for_request(request)
        study = get_object_or_404(queryset.select_related("dataset"), pk=pk)

        index = int(index)
        if index >= study.dataset.file_count:
            return Response(status=status.HTTP_204_NO_CONTENT)

        items = util.deterministic_shuffle(
            study.dataset.file_list,
            util.seed_from(request.user, session_for_request(request), pk)
        )
        file_data = util.extract_file_data(os.path.join(settings.MEDIA_ROOT, study.dataset.archive.path), items[index])

        return HttpResponse(file_data, content_type=magic.from_buffer(file_data, mime=True))

    @action(detail=True)
    def postponed(self, request, pk=None):
        if request.user.is_anonymous and not util.check_tag(pk, request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        queryset = study_queryset_for_request(request)
        ui = get_object_or_404(queryset, pk=pk).ui

        if ui.postpone is None:
            return Response(status=status.HTTP_400_BAD_REQUEST)

        serializer = PostponedSerializer({"images": get_postponed_for_request(request, pk, ui.postpone)})
        return Response(serializer.data)

    @extend_schema(responses=PostponedSerializer)
    @action(detail=True)
    def skipped(self, request, pk=None):
        """The images the requester swiped past without a stored answer (so the swipe view can offer them again)."""
        if request.user.is_anonymous and not util.check_tag(pk, request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        study = get_object_or_404(study_queryset_for_request(request), pk=pk)
        serializer = PostponedSerializer({"images": skipped_indices(get_answered_for_request(request, study.id))})
        return Response(serializer.data)

    @extend_schema(request=StudyCreateSerializer, responses=StudyCreateSerializer)
    def create(self, request):
        serializer = StudyCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        study = serializer.save()
        return Response(StudyCreateSerializer(study).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=StudyProgressSerializer)
    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """Takes the study off the reviewers' overview (its end is now). Nothing is deleted: the answers stay and can still be read."""
        study = get_object_or_404(Study.objects.select_related("dataset", "group", "ui"), pk=pk)
        study.end_date = datetime.datetime.now(datetime.timezone.utc)
        study.save(update_fields=["end_date"])
        return Response(StudyProgressSerializer(study_progress(study)).data)

    @extend_schema(request=None, responses=StudyProgressSerializer(many=True))
    @action(detail=False, methods=["get"], url_path="all")
    def all_studies(self, request):
        """Every study with its progress, for the staff overview (no matter who may take part)."""
        studies = Study.objects.select_related("dataset", "group", "ui").order_by("-pub_date")
        return Response(StudyProgressSerializer([study_progress(st) for st in studies], many=True).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("user", OpenApiTypes.UUID, description="Only this reviewer's answers."),
            OpenApiParameter("choice", str, enum=["left", "right", "up", "down"], description="Only this answer."),
            OpenApiParameter("offset", int, description="First answer of the page. Default 0."),
            OpenApiParameter("limit", int, description=f"Page size, at most {MAX_PAGE}. Default 100."),
        ],
        responses=StudyAnswerPageSerializer,
    )
    @action(detail=True, methods=["get"])
    def answers(self, request, pk=None):
        """The individual answers of the study's reviewers (latest per image, as in the export), by image index."""
        study = get_object_or_404(Study.objects.select_related("dataset", "ui"), pk=pk)
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            limit = min(MAX_PAGE, max(1, int(request.query_params.get("limit", 100))))
        except ValueError:
            return Response({"detail": "offset and limit must be integers"}, status=status.HTTP_400_BAD_REQUEST)

        rows = get_queryset_users(study.id).select_related("user")
        user = request.query_params.get("user")
        if user:
            try:
                rows = rows.filter(user_id=uuid.UUID(user))
            except ValueError:
                return Response({"detail": "user must be a UUID"}, status=status.HTTP_400_BAD_REQUEST)
        choice = request.query_params.get("choice")
        if choice:
            if choice not in ("left", "right", "up", "down"):
                return Response({"detail": "choice must be left, right, up or down"}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(choice=choice)
        rows = rows.order_by("index", "user__username")

        labels = study.ui.labels or {}
        position = {name: i for i, name in enumerate(study.dataset.file_list or [])}
        page = [
            {
                "user": r.user_id, "username": r.user.username if r.user else "(deleted user)",
                "index": r.index, "file": r.file, "dataset_index": position.get(r.file), "choice": r.choice,
                "label": (labels.get(r.choice) or {}).get("text"), "date": r.date,
            }
            for r in rows[offset:offset + limit]
        ]
        return Response(StudyAnswerPageSerializer({
            "study": study.id, "dataset": study.dataset_id, "total": rows.count(),
            "offset": offset, "limit": limit, "answers": page,
        }).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("user", OpenApiTypes.UUID, required=True, description="The reviewer."),
            OpenApiParameter("scope", str, enum=["skipped", "all"], description="`skipped` (default): only images swiped past without a stored answer. `all`: every image without an answer."),
            OpenApiParameter("offset", int, description="First image of the page. Default 0."),
            OpenApiParameter("limit", int, description=f"Page size, at most {MAX_PAGE}. Default 100."),
        ],
        responses=UnansweredPageSerializer,
    )
    @action(detail=True, methods=["get"])
    def unanswered(self, request, pk=None):
        """The images a reviewer has no answer for, in the order they see them.

        A reviewer who swiped through everything but has `skipped` images shows as finished in the swipe view, although
        the export lacks those images."""
        study = get_object_or_404(Study.objects.select_related("dataset"), pk=pk)
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            limit = min(MAX_PAGE, max(1, int(request.query_params.get("limit", 100))))
            user_id = uuid.UUID(request.query_params.get("user", ""))
        except ValueError:
            return Response({"detail": "user must be a UUID, offset and limit integers"}, status=status.HTTP_400_BAD_REQUEST)
        scope = request.query_params.get("scope", "skipped")
        if scope not in ("skipped", "all"):
            return Response({"detail": "scope must be skipped or all"}, status=status.HTTP_400_BAD_REQUEST)

        user = get_object_or_404(User.objects.all(), pk=user_id)
        answered = set(ClassificationUser.objects.filter(study=study, user=user).values_list("index", flat=True))
        position = max(answered) + 1 if answered else 0

        file_count = study.dataset.file_count or 0
        missing = [i for i in range(position if scope == "skipped" else file_count) if i not in answered]

        files = util.deterministic_shuffle(study.dataset.file_list or [], util.seed_from(user, "-", str(study.id)))
        position_in_dataset = {name: i for i, name in enumerate(study.dataset.file_list or [])}
        page = [
            {"index": i, "file": files[i], "dataset_index": position_in_dataset.get(files[i]), "skipped": i < position}
            for i in missing[offset:offset + limit]
        ]
        return Response(UnansweredPageSerializer({
            "study": study.id, "dataset": study.dataset_id, "user": user.id, "position": position,
            "total": len(missing), "offset": offset, "limit": limit, "images": page,
        }).data)

    @extend_schema(request=None, responses=StudyProgressSerializer)
    @action(detail=True, methods=["get"])
    def progress(self, request, pk=None):
        """How many images each reviewer has classified. A reviewer is complete once every image has an answer.

        Members of the study's group are listed even if they have not started yet."""
        study = get_object_or_404(Study.objects.select_related("dataset", "group", "ui"), pk=pk)
        return Response(StudyProgressSerializer(study_progress(study)).data)
