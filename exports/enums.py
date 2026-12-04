from enum import Enum

from django.db import models


class DefaultExportTypes(Enum):
    PLAIN = "plain"

    @staticmethod
    def default() -> str:
        return DefaultExportTypes.PLAIN.value

    @property
    def allow_download(self) -> bool:
        return True

    @property
    def allow_to_clean(self) -> bool:
        return True


class StatType(str, Enum):
    INT = "Integer"
    TXT = "Text"
    SIZE_BYTES = "SizeBytes"


class ExportPurpose(models.TextChoices):
    CARE_SUPPORT = "care_support", "Appui au soin"
    ACTIVITY_MANAGEMENT = "activity_management", "Pilotage de l'activité"
    INTERNAL_RESEARCH = "internal_research", "Recherche interne"
