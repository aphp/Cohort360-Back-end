from drf_spectacular.utils import OpenApiExample, extend_schema_field, extend_schema_serializer
from rest_framework import serializers

from admin_cohort.models import User
from feature_flags.models import FeatureFlag, FeatureFlagHistory, FeatureFlagUser


class AuthorSerializer(serializers.ModelSerializer):
    display_name = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = ["username", "display_name"]


class FeatureFlagChangeSerializer(serializers.ModelSerializer):
    datetime = serializers.DateTimeField(source="insert_datetime", read_only=True)
    author = AuthorSerializer(read_only=True)

    class Meta:
        model = FeatureFlagHistory
        fields = ["action", "datetime", "author"]


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "Flag opened to a user list",
            value={
                "id": 1,
                "key": "SOME_FEATURE",
                "label": "Some feature",
                "description": "What the feature changes for the user",
                "is_temporary": True,
                "enabled": True,
                "audience": "USER_LIST",
                "last_change": {
                    "action": "RESTRICTED_TO_LIST",
                    "datetime": "2026-12-15T14:31:55Z",
                    "author": {"username": "1234567", "display_name": "John DOE (1234567)"},
                },
            },
            response_only=True,
        ),
        OpenApiExample(
            "Flag never changed from the screen",
            value={
                "id": 2,
                "key": "OTHER_FEATURE",
                "label": "Other feature",
                "description": "What the feature changes for the user",
                "is_temporary": False,
                "enabled": False,
                "audience": "ALL_USERS",
                "last_change": None,
            },
            response_only=True,
        ),
        OpenApiExample("Enable a flag", value={"enabled": True}, request_only=True),
        OpenApiExample("Open a flag to its user list only", value={"audience": "USER_LIST"}, request_only=True),
    ]
)
class FeatureFlagSerializer(serializers.ModelSerializer):
    # the state and the audience are the only fields of the flag changed from the screen, the user list has its own routes
    EDITABLE_FIELDS = {"enabled", "audience"}

    last_change = serializers.SerializerMethodField(help_text="Latest change made from the screen, null if the flag was never changed")

    class Meta:
        model = FeatureFlag
        fields = ["id", "key", "label", "description", "is_temporary", "enabled", "audience", "last_change"]
        # key, label, description and type are set by the developers when the flag is created
        read_only_fields = ["id", "key", "label", "description", "is_temporary"]

    @extend_schema_field(FeatureFlagChangeSerializer(allow_null=True))
    def get_last_change(self, flag: FeatureFlag) -> dict | None:
        # `last_changes` is prefetched by feature_flags_service.with_last_change
        last_changes = getattr(flag, "last_changes", None)
        return FeatureFlagChangeSerializer(last_changes[0]).data if last_changes else None

    def validate(self, attrs):
        # read-only fields are silently ignored by DRF: refuse them so that a client never believes it changed them
        not_editable = sorted(set(self.initial_data) - self.EDITABLE_FIELDS)
        if not_editable:
            raise serializers.ValidationError({field: "This field cannot be changed." for field in not_editable})
        if not attrs:
            raise serializers.ValidationError("Nothing to change: send `enabled` and/or `audience`.")
        return attrs


@extend_schema_serializer(
    examples=[
        OpenApiExample(
            "User with an active access",
            value={"username": "1234567", "display_name": "John DOE (1234567)", "has_active_access": True, "added_at": "2026-12-15T14:31:55Z"},
            response_only=True,
        ),
        OpenApiExample(
            "User whose access has expired since being added",
            value={"username": "7654321", "display_name": "Jane DOE (7654321)", "has_active_access": False, "added_at": "2026-01-10T09:00:00Z"},
            response_only=True,
        ),
    ]
)
class FeatureFlagUserSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    display_name = serializers.CharField(source="user.display_name", read_only=True)
    has_active_access = serializers.BooleanField(
        read_only=True, help_text="Active profile with an access valid today: `Accès actif` / `Aucun accès actif` tag"
    )
    added_at = serializers.DateTimeField(source="insert_datetime", read_only=True)

    class Meta:
        model = FeatureFlagUser
        fields = ["username", "display_name", "has_active_access", "added_at"]


@extend_schema_serializer(examples=[OpenApiExample("Add a user", value={"username": "1234567"}, request_only=True)])
class FeatureFlagUserAddSerializer(serializers.Serializer):
    username = serializers.CharField(help_text="Username of the user to add, as returned by GET /users/?search=...&with_access=true")
