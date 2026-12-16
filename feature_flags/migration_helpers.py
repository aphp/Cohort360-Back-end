"""
Helpers for the data migrations that add or remove a feature flag, so that it is always done the same way.
Migrations never write history: the history only records the changes made from the screen.
They take `apps`, the models as they are at the migration, never the current models.
"""

from django.utils import timezone


def flags(apps):
    """The flags as the migration sees them: its manager does not hide the removed flags"""
    return apps.get_model("feature_flags", "FeatureFlag").objects


def create_feature_flag(apps, key: str, label: str, description: str, is_temporary: bool, enabled: bool = False, audience: str = "ALL_USERS"):
    """Creates the flag; a key already used, even by a removed flag, is refused: a key is never reused"""
    flags(apps).create(key=key, label=label, description=description, is_temporary=is_temporary, enabled=enabled, audience=audience)


def rollback_feature_flag_creation(apps, key: str):
    """
    Only as the `reverse_code` of a migration that creates a flag, to roll this migration back: really deletes the flag and its user list.
    Refused once the flag was changed from the screen (its history protects it), so that no history is lost.
    """
    flags(apps).filter(key=key).delete()


def remove_feature_flag(apps, key: str):
    """For a temporary flag removed from the code: it leaves the screen and stays closed to all, its history is kept"""
    flags(apps).filter(key=key, delete_datetime__isnull=True).update(delete_datetime=timezone.now())


def rollback_feature_flag_removal(apps, key: str):
    """Only as the `reverse_code` of a migration that removes a flag, to roll this migration back: the flag is back on the screen"""
    flags(apps).filter(key=key).update(delete_datetime=None)
