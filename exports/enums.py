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


class ExecutionCondition(models.TextChoices):
    RESEARCH_PROJECT = "research_project", "Projet de recherche"
    CLINICAL_RESEARCH_SUPPORT = "clinical_research_support", "Appui à un projet de recherche clinique"
    SCIENCE_THESIS = "science_thesis", "Thèse de sciences"
    RESIDENT_THESIS = "resident_thesis", "Thèse d'interne"
    DES_DISSERTATION = "des_dissertation", "Mémoire DES"
    MASTER_DISSERTATION = "master_dissertation", "Mémoire M2"
    MIDWIFE_DISSERTATION = "midwife_dissertation", "Mémoire sage-femme"
    OTHER = "other", "Autre"


# Execution conditions that need free text details, and the only ones allowed to have them
EXECUTION_CONDITIONS_WITH_DETAILS = (ExecutionCondition.CLINICAL_RESEARCH_SUPPORT, ExecutionCondition.OTHER)
