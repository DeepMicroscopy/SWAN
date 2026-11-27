import os
import zipfile

import magic
from django.http.response import HttpResponse
from django.shortcuts import get_object_or_404
from django.db.models import Count, Q
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiTypes
from rest_framework import mixins, serializers, viewsets, status
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from app import util
from app.models import Dataset, Study
from swan import settings


class DatasetSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Dataset
        fields = ["id", "title", "archive", "file_count", "file_list"]
        read_only_fields = ["file_count", "file_list"]

    def validate_archive(self, archive):
        if not zipfile.is_zipfile(archive):
            raise serializers.ValidationError("The archive must be a zip file.")
        archive.seek(0)
        return archive


class DatasetSummarySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    title = serializers.CharField()
    file_count = serializers.IntegerField(allow_null=True)
    created_at = serializers.DateTimeField()
    study_count = serializers.IntegerField()
    solution_count = serializers.IntegerField(help_text="Studies on this dataset that have a solution.")


class DatasetFileSerializer(serializers.Serializer):
    index = serializers.IntegerField(help_text="Position in the dataset (usable with the entry endpoint).")
    name = serializers.CharField()
    has_solution = serializers.BooleanField()
    solution_text = serializers.CharField(allow_null=True)
    solution_choice = serializers.CharField(allow_null=True)
    studies = serializers.ListField(child=serializers.CharField(), help_text="Titles of studies whose solution covers this file.")


class DatasetFilePageSerializer(serializers.Serializer):
    total = serializers.IntegerField(help_text="Number of files matching the filter.")
    offset = serializers.IntegerField()
    limit = serializers.IntegerField()
    files = DatasetFileSerializer(many=True)


MAX_PAGE = 500


def _solutions_for(dataset: Dataset, study_id=None) -> dict[str, dict]:
    """file name -> {text, choice, studies} over the solutions of the studies on this dataset."""
    studies = Study.objects.filter(dataset=dataset, solution__isnull=False).select_related("solution")
    if study_id:
        studies = studies.filter(pk=study_id)
    result: dict[str, dict] = {}
    for study in studies:
        for name, entry in (study.solution.config or {}).items():
            if not isinstance(entry, dict):
                continue
            slot = result.setdefault(name, {"text": None, "choice": None, "studies": []})
            # the first non-empty answer wins, every study that has the file is listed
            slot["text"] = slot["text"] or entry.get("text") or None
            slot["choice"] = slot["choice"] or entry.get("choice") or None
            slot["studies"].append(study.title)
    return result


@extend_schema(tags=['Dataset'])
class DatasetViewSet(mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Dataset.objects.all()
    serializer_class = DatasetSerializer
    permission_classes = [IsAdminUser]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @extend_schema(responses=DatasetSummarySerializer(many=True))
    @action(detail=False, methods=["get"])
    def summary(self, request):
        """All datasets without their file lists, with how many studies (and solutions) they have."""
        rows = Dataset.objects.annotate(
            study_count=Count("study", distinct=True),
            solution_count=Count("study", filter=Q(study__solution__isnull=False), distinct=True),
        ).order_by("-updated_at")
        return Response(DatasetSummarySerializer(rows, many=True).data)

    @extend_schema(
        parameters=[
            OpenApiParameter("offset", int, description="First file of the page. Default 0."),
            OpenApiParameter("limit", int, description=f"Page size, at most {MAX_PAGE}. Default 100."),
            OpenApiParameter("solutions", str, enum=["all", "with", "without"], description="Only files with / without a solution. Default all."),
            OpenApiParameter("study", str, description="Only look at the solution of this study."),
            OpenApiParameter("q", str, description="Substring of the file name."),
        ],
        responses=DatasetFilePageSerializer,
    )
    @action(detail=True, methods=["get"])
    def files(self, request, pk=None):
        """A page of the dataset's files, each with the solution (if any study on this dataset has one)."""
        dataset = get_object_or_404(Dataset.objects.all(), pk=pk)
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            limit = min(MAX_PAGE, max(1, int(request.query_params.get("limit", 100))))
        except ValueError:
            return Response({"detail": "offset and limit must be integers"}, status=status.HTTP_400_BAD_REQUEST)
        mode = request.query_params.get("solutions", "all")
        if mode not in ("all", "with", "without"):
            return Response({"detail": "solutions must be all, with or without"}, status=status.HTTP_400_BAD_REQUEST)
        needle = request.query_params.get("q", "").lower()

        solutions = _solutions_for(dataset, request.query_params.get("study") or None)
        rows = []
        for index, name in enumerate(dataset.file_list or []):
            if needle and needle not in name.lower():
                continue
            solution = solutions.get(name)
            if (mode == "with" and solution is None) or (mode == "without" and solution is not None):
                continue
            rows.append({
                "index": index, "name": name, "has_solution": solution is not None,
                "solution_text": solution["text"] if solution else None,
                "solution_choice": solution["choice"] if solution else None,
                "studies": solution["studies"] if solution else [],
            })

        page = {"total": len(rows), "offset": offset, "limit": limit, "files": rows[offset:offset + limit]}
        return Response(DatasetFilePageSerializer(page).data)

    @extend_schema(
        operation_id="v1_datasets_retrieve_entry",
        responses=OpenApiTypes.BINARY,
        description="The file at the index of the dataset",
    )
    @action(detail=True, url_path="(?P<index>[0-9]+)", renderer_classes=[util.FileRenderer])
    def entry(self, request, pk=None, index: int = None):
        index = int(index)
        queryset = Dataset.objects.all()
        dataset = get_object_or_404(queryset, pk=pk)

        if index >= dataset.file_count:
            return Response(status=status.HTTP_204_NO_CONTENT)

        file_data = util.extract_file_data(
            os.path.join(settings.MEDIA_ROOT, dataset.archive.path),
            dataset.file_list[index]
        )

        return HttpResponse(file_data, content_type=magic.from_buffer(file_data, mime=True))
