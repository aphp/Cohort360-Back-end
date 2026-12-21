"""Plain descriptions of the known export failures, shown to the admins in the failure email (ref #3907).

To add a case: add a `FailureDescription` below and an example of its message in `tests/test_failure_descriptions.py`.
The first pattern found in the failure reason wins: keep the specific cases above the generic ones.
"""

import re
from typing import NamedTuple


class FailureDescription(NamedTuple):
    pattern: str  # regular expression, case-insensitive
    description: str


FAILURE_DESCRIPTIONS = (
    # cohort to export
    FailureDescription(
        r"la cohorte filtrée est vide",
        "Aucun patient ne correspond au filtre de cette table : il n'y a rien à exporter. Ce n'est pas une panne.",
    ),
    FailureDescription(r"CohortNotExist", "La cohorte n'existe pas ou est vide côté DataExporter."),
    # tracking of the job
    FailureDescription(
        r"status unknown after \d+ attempts|API status: (NotFound|flowerNotAccessible)\b",
        "Le suivi du job est perdu. Il tourne peut-être encore : vérifier avant de relancer.",
    ),
    FailureDescription(r"API status: Revoked\b", "Le job a été annulé."),
    FailureDescription(r"API status: FinishedWithTimeout\b", "Le job a dépassé la durée maximale autorisée."),
    # failure of the job itself
    FailureDescription(r"\bOOM\b|OutOfMemory", "Le job a manqué de mémoire : l'export est probablement trop volumineux."),
    FailureDescription(r"\bpods? \S+ not found", "Le job s'est arrêté brutalement : son pod Kubernetes a disparu."),
    FailureDescription(
        r"API status: .*(Connection refused|timed out)",
        "Le job n'a pas pu joindre un service dont il dépend : voir son adresse dans les détails.",
    ),
    # answer of the called service
    FailureDescription(r"invalid user", "Le compte Unix du datalab ou de l'utilisateur technique n'existe pas sur Hadoop."),
    FailureDescription(r"no job ID in the response", "Le service a répondu, mais sans lancer de job."),
    FailureDescription(r"\b(HTTP|answered) 504: ", "Le service n'a pas répondu à temps : il est indisponible ou surchargé."),
    FailureDescription(r"\b(HTTP|answered) 50[23]: ", "Le service est indisponible : il est arrêté ou en cours de redémarrage."),
    FailureDescription(r"\b(HTTP|answered) 500: ", "Le service a rencontré une erreur interne : consulter ses logs."),
    FailureDescription(r"\b(HTTP|answered) 40[13]: ", "Accès refusé : le token est invalide, expiré ou sans les droits nécessaires."),
    FailureDescription(r"\b(HTTP|answered) 404: ", "L'adresse appelée n'existe pas : vérifier l'URL configurée."),
    FailureDescription(r"\b(HTTP|answered) (400|422): ", "Le service a refusé la demande : ses paramètres sont invalides."),
    FailureDescription(r"\bHTTP 200: ", "Le service a renvoyé une réponse inattendue, par exemple une page de maintenance."),
    # no answer at all
    FailureDescription(r"timed out", "Le service n'a pas répondu à temps : il est indisponible ou surchargé."),
    FailureDescription(
        r"Connection refused|Failed to resolve|Name or service not known",
        "Le service est injoignable : il est arrêté ou son adresse est incorrecte.",
    ),
)


def describe_failure(reason: str) -> str:
    """The description of a known failure, empty when the reason matches none"""
    for pattern, description in FAILURE_DESCRIPTIONS:
        if re.search(pattern, reason, flags=re.IGNORECASE | re.DOTALL):
            return description
    return ""
