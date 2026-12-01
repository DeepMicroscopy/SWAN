import base64
import os
import uuid

import magic
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAdminUser
from rest_framework.response import Response

from app import util
from app.models import ClassificationUser, ClassificationAnonymous, Classification, Study
from app.views.util import study_queryset_for_request, session_for_request
from swan import settings


class ClassifyInputSerializer(serializers.Serializer):
    study = serializers.UUIDField(required=True)
    choice = serializers.ChoiceField(required=True, choices=("up", "down", "left", "right"))
    index = serializers.IntegerField(required=True)


class SolutionSerializer(serializers.Serializer):
    text = serializers.CharField(default="")
    choice = serializers.CharField(default="")


class EducationSerializer(serializers.Serializer):
    solution = SolutionSerializer()
    proof = serializers.CharField(allow_null=True)


class ClassifyOutputSerializer(serializers.Serializer):
    study = serializers.UUIDField(source="study_id")
    choice = serializers.CharField()
    index = serializers.IntegerField()
    education = serializers.SerializerMethodField(allow_null=True)

    @staticmethod
    @extend_schema_field(EducationSerializer)
    def get_education(obj: Classification):
        if not hasattr(obj.study, "solution"):
            return None

        # noinspection PyUnresolvedReferences
        solution = obj.study.solution

        if obj.file not in solution.config:
            solution.config[obj.file] = {"text": "", "choice": ""}
            solution.save(update_fields=["config"])

        try:
            file_data = util.extract_file_data(os.path.join(settings.MEDIA_ROOT, solution.archive.path), obj.file)
            mime_type = magic.from_buffer(file_data, mime=True)
            proof = f"data:{mime_type};base64,{base64.b64encode(file_data).decode()}"
        except KeyError:
            proof = None

        serializer = EducationSerializer({
            "solution": solution.config[obj.file],
            "proof": proof
        })
        return serializer.data


class BulkItemSerializer(serializers.Serializer):
    index = serializers.IntegerField(min_value=0)
    choice = serializers.ChoiceField(choices=("up", "down", "left", "right"))


class BulkInputSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    items = BulkItemSerializer(many=True, allow_empty=False, max_length=2000)


class CurrentChoiceSerializer(serializers.Serializer):
    index = serializers.IntegerField()
    choice = serializers.CharField()


class CurrentChoicesSerializer(serializers.Serializer):
    study = serializers.UUIDField()
    choices = CurrentChoiceSerializer(many=True)


@extend_schema(tags=['Classify'])
class ClassifyViewSet(viewsets.ViewSet):
    def get_queryset(self):
        if self.action in ("create", "bulk"):
            return ClassificationUser.objects.all()
        elif self.action in ("view", "current"):
            return Study.objects.all()
        else:
            raise Exception()

    def get_permissions(self):
        if self.action in ("create", "view", "bulk", "current"):
            return [AllowAny()]
        else:
            return [IsAdminUser()]

    @extend_schema(
        request=None,
        responses=ClassifyOutputSerializer,
    )
    @action(detail=True, url_path='(?P<index>[0-9]+)')
    def view(self, request, pk=None, index=None):
        if request.user.is_anonymous and not util.check_tag(str(pk), request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        queryset = study_queryset_for_request(request)
        study = get_object_or_404(queryset, pk=pk)

        if request.user.is_authenticated:
            result = ClassificationUser.objects.filter(user=request.user, study=study, index=index)
        else:
            result = ClassificationAnonymous.objects.filter(session=session_for_request(request), study=study, index=index)

        ordered = result.order_by("-date")
        if ordered.count() == 0:
            return Response(status=status.HTTP_400_BAD_REQUEST)

        serializer = ClassifyOutputSerializer(ordered.first())
        return Response(serializer.data)

    @extend_schema(
        request=ClassifyInputSerializer,
        responses=ClassifyOutputSerializer,
    )
    def create(self, request):
        serializer = ClassifyInputSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        study_id: uuid.UUID = data["study"]

        if request.user.is_anonymous and not util.check_tag(str(study_id), request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        queryset = study_queryset_for_request(request)
        study = get_object_or_404(queryset.select_related("dataset"), pk=study_id)

        if data["index"] >= study.dataset.file_count:
            return HttpResponse("index too large", status=400)

        items = util.deterministic_shuffle(
            study.dataset.file_list,
            util.seed_from(request.user, session_for_request(request), data["study"])
        )
        file = items[data["index"]]

        if request.user.is_authenticated:
            result = ClassificationUser.objects.create(
                date=timezone.now(),
                user=request.user,
                study_id=data["study"], file=file, choice=data["choice"], index=data["index"]
            )
        else:
            result = ClassificationAnonymous.objects.create(
                date=timezone.now(),
                session=session_for_request(request),
                study_id=data["study"], file=file, choice=data["choice"], index=data["index"]
            )

        serializer = ClassifyOutputSerializer(result)
        return Response(serializer.data)

    @extend_schema(request=None, responses=CurrentChoicesSerializer)
    @action(detail=True, methods=["get"], url_path="all")
    def current(self, request, pk=None):
        """The latest answer for every image the requester has classified in this study (for the grid view)."""
        if request.user.is_anonymous and not util.check_tag(str(pk), request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        study = get_object_or_404(study_queryset_for_request(request), pk=pk)

        if request.user.is_authenticated:
            rows = ClassificationUser.objects.filter(user=request.user, study=study)
        else:
            rows = ClassificationAnonymous.objects.filter(session=session_for_request(request), study=study)

        latest: dict[int, str] = {}
        for index, choice in rows.order_by("date").values_list("index", "choice"):
            latest[index] = choice

        return Response(CurrentChoicesSerializer({
            "study": study.id,
            "choices": [{"index": i, "choice": c} for i, c in sorted(latest.items())],
        }).data)

    @extend_schema(request=BulkInputSerializer, responses=CurrentChoicesSerializer)
    @action(detail=False, methods=["post"])
    def bulk(self, request):
        """Classify many images at once. Like `create`, answers are appended; the newest one wins.

        All items are validated first, nothing is stored if one index is out of range."""
        serializer = BulkInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        study_id: uuid.UUID = data["study"]

        if request.user.is_anonymous and not util.check_tag(str(study_id), request.COOKIES.get("anonymous")):
            return Response({"detail": "invalid authentication tag"}, status=status.HTTP_403_FORBIDDEN)

        study = get_object_or_404(study_queryset_for_request(request).select_related("dataset"), pk=study_id)

        too_large = [i["index"] for i in data["items"] if i["index"] >= (study.dataset.file_count or 0)]
        if too_large:
            return Response({"detail": f"index too large: {too_large[0]}"}, status=status.HTTP_400_BAD_REQUEST)

        items = util.deterministic_shuffle(
            study.dataset.file_list,
            util.seed_from(request.user, session_for_request(request), str(study_id))
        )
        now = timezone.now()
        # one row per image, the last item wins (equal timestamps would make the order ambiguous)
        data["items"] = list({i["index"]: i for i in data["items"]}.values())

        with transaction.atomic():
            if request.user.is_authenticated:
                ClassificationUser.objects.bulk_create([
                    ClassificationUser(date=now, user=request.user, study=study, file=items[i["index"]],
                                       choice=i["choice"], index=i["index"])
                    for i in data["items"]
                ])
            else:
                session = session_for_request(request)
                ClassificationAnonymous.objects.bulk_create([
                    ClassificationAnonymous(date=now, session=session, study=study, file=items[i["index"]],
                                            choice=i["choice"], index=i["index"])
                    for i in data["items"]
                ])

        # same newest-wins view as `current`
        latest: dict[int, str] = {}
        for i in data["items"]:
            latest[i["index"]] = i["choice"]
        return Response(CurrentChoicesSerializer({
            "study": study.id,
            "choices": [{"index": i, "choice": c} for i, c in sorted(latest.items())],
        }).data)
