from django.db.models import Count
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, viewsets
from rest_framework.permissions import IsAdminUser

from app.models import Ui, Directions
from app.views.study import UiDirectionSerializer


class UiAdminLabelSerializer(serializers.Serializer):
    """A direction that is left out (or null) is disabled."""
    left = UiDirectionSerializer(allow_null=True, required=False)
    right = UiDirectionSerializer(allow_null=True, required=False)
    up = UiDirectionSerializer(allow_null=True, required=False)
    down = UiDirectionSerializer(allow_null=True, required=False)


class UiAdminSerializer(serializers.ModelSerializer):
    labels = UiAdminLabelSerializer()
    study_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Ui
        fields = ["id", "title", "labels", "postpone", "pixelated", "default_scale", "study_count"]

    def validate_labels(self, labels):
        enabled = {d for d, v in labels.items() if v}
        if not enabled:
            raise serializers.ValidationError("At least one direction needs a label.")
        return labels

    def validate(self, attrs):
        labels = attrs.get("labels", self.instance.labels if self.instance else {})
        postpone = attrs.get("postpone", self.instance.postpone if self.instance else None)
        if postpone and postpone not in Directions.values:
            raise serializers.ValidationError({"postpone": "Not a direction."})
        if postpone and not labels.get(postpone):
            raise serializers.ValidationError({"postpone": "The postpone direction needs a label."})
        return attrs

    def validate_default_scale(self, value):
        if not 10 <= value <= 1000:
            raise serializers.ValidationError("The scale must be between 10 and 1000 percent.")
        return value


@extend_schema(tags=['Ui'])
class UiViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin,
                viewsets.GenericViewSet):
    """The swipe interface (labels per direction) that studies are shown with.

    A UI that studies already use can be edited, but that changes how those studies look - the label *texts* of old
    answers are resolved at export time."""
    queryset = Ui.objects.annotate(study_count=Count("study")).order_by("title")
    serializer_class = UiAdminSerializer
    permission_classes = [IsAdminUser]
    pagination_class = None
