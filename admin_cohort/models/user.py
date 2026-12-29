from typing import Optional

from django.contrib.auth.base_user import AbstractBaseUser
from django.db import models

from admin_cohort.models import BaseModel


class User(AbstractBaseUser, BaseModel):
    ONBOARDING_TOTAL_STEPS = 3
    ONBOARDING_STEP_PRE_EXISTING = -1

    USERNAME_FIELD = "username"
    username = models.CharField(unique=True, primary_key=True, null=False, max_length=30)  # type: ignore[assignment]
    email = models.EmailField("email address", max_length=254, unique=True, null=True)
    firstname = models.CharField(blank=True, null=True)
    lastname = models.CharField(blank=True, null=True)
    password = models.CharField(blank=True, null=True, max_length=128)  # type: ignore[assignment]
    created_by = models.ForeignKey("self", on_delete=models.SET_NULL, related_name="created_users", null=True, blank=True, db_column="created_by")
    updated_by = models.ForeignKey("self", on_delete=models.SET_NULL, related_name="updated_users", null=True, blank=True, db_column="updated_by")
    onboarding_step = models.SmallIntegerField(default=0)
    onboarding_completed_at = models.DateTimeField(blank=True, null=True)
    charter_signed_at = models.DateTimeField(blank=True, null=True)

    impersonated_by: Optional[str] = None

    def __str__(self):
        return f"{self.firstname} {self.lastname} ({self.username})"

    def __repr__(self):
        return f"User {self})"

    @property
    def display_name(self) -> str:
        deleted_suffix = self.delete_datetime and " (deleted)" or ""
        return f"{self}{deleted_suffix}"

    class Meta:
        db_table = "user"
