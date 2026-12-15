from django.db import models
from django.db.models import UniqueConstraint

from admin_cohort.models import BaseModel, User


class Audience(models.TextChoices):
    ALL_USERS = "ALL_USERS", "All users"
    USER_LIST = "USER_LIST", "User list"


class HistoryAction(models.TextChoices):
    ENABLED = "ENABLED", "Enabled"
    DISABLED = "DISABLED", "Disabled"
    OPENED_TO_ALL = "OPENED_TO_ALL", "Opened to all users"
    RESTRICTED_TO_LIST = "RESTRICTED_TO_LIST", "Restricted to the user list"
    USER_ADDED = "USER_ADDED", "User added to the list"
    USER_REMOVED = "USER_REMOVED", "User removed from the list"


class FeatureFlag(BaseModel):
    # Unique even among removed flags, which stay in the table (soft delete) with their history.
    # A key is never reused: two different features sharing a key would be mistaken for one in the history.
    key = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=255)
    description = models.TextField()
    is_temporary = models.BooleanField(default=True)
    enabled = models.BooleanField(default=False)
    audience = models.CharField(max_length=20, choices=Audience.choices, default=Audience.ALL_USERS)

    def __str__(self):
        return self.key


class FeatureFlagUser(models.Model):
    # No soft delete: a removed row is really deleted, so that the user can be added again later.
    flag = models.ForeignKey(FeatureFlag, on_delete=models.CASCADE, related_name="users")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="feature_flags_user")
    insert_datetime = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [UniqueConstraint(name="unique_feature_flag_user", fields=["flag", "user"])]


class FeatureFlagHistory(BaseModel):
    flag = models.ForeignKey(FeatureFlag, on_delete=models.PROTECT, related_name="history")
    action = models.CharField(max_length=30, choices=HistoryAction.choices)
    # Only set for USER_ADDED and USER_REMOVED
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    author = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
