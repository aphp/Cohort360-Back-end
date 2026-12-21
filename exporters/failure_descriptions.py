"""Plain descriptions of the known export failures, shown to the admins in the failure email (ref #3907).

To add a case: add a `FailureDescription` below and an example of its message in `tests/test_failure_descriptions.py`.
The first pattern found in the failure reason wins: keep the specific cases above the generic ones.
"""

import re
from typing import NamedTuple

from exporters.enums import DATA_EXPORTER, FINALISATION, HADOOP_API, QUERY_EXECUTOR


class FailureDescription(NamedTuple):
    pattern: str  # regular expression, case-insensitive; its named groups can be used in the texts, e.g. `{pod}`
    explanation: str
    instruction: str  # what the admins should do; `{team}` is the team of the failing service


# team in charge of each service named in the failure reasons
TEAMS = {
    QUERY_EXECUTOR: "ISD",
    DATA_EXPORTER: "ISD",
    HADOOP_API: "ISD",
    # datalab rights: this step calls the Hadoop API too, but another team handles it (see `ExportThirdPartyStep.DATALAB_RIGHTS`)
    FINALISATION: "SAT",
}
DEFAULT_TEAM = "D&P"

RETRY_THEN_WARN = "Relancer l'export ; si l'erreur persiste, prévenir {team}."

FAILURE_DESCRIPTIONS = (
    # cohort to export
    FailureDescription(
        r"la cohorte filtrée est vide",
        "Aucun patient ne correspond au filtre de cette table : il n'y a rien à exporter. Ce n'est pas une panne.",
        "Ne pas relancer : demander à l'utilisateur de modifier le filtre ou de retirer la table.",
    ),
    FailureDescription(
        r"CohortNotExist",
        "La cohorte n'existe pas ou est vide côté DataExporter.",
        "Vérifier la cohorte avant de relancer ; si elle n'est pas vide, prévenir {team}.",
    ),
    # tracking of the job
    FailureDescription(
        r"status unknown after \d+ attempts|API status: (NotFound|flowerNotAccessible)\b",
        "Le suivi du job est perdu : il tourne peut-être encore.",
        "Vérifier son état avec GET /task_status et ne relancer que s'il est arrêté ou en échec.",
    ),
    FailureDescription(r"API status: Revoked\b", "Le job a été annulé.", "Demander la raison à {team} avant de relancer."),
    FailureDescription(
        r"API status: FinishedWithTimeout\b",
        "Le job a dépassé la durée maximale autorisée.",
        "Relancer l'export ; si l'erreur persiste, réduire son contenu ou prévenir {team}.",
    ),
    # failure of the job itself
    FailureDescription(
        r"\bOOM\b|OutOfMemory",
        "Le job a manqué de mémoire : l'export est probablement trop volumineux.",
        "Ne pas relancer tel quel : réduire l'export (tables, patients) ou demander plus de mémoire à {team}.",
    ),
    FailureDescription(
        r"\bpods? \"?(?P<pod>[^\s\"]+)\"? not found",
        "Le job s'est arrêté brutalement : son pod Kubernetes `{pod}` (driver Spark) a disparu.",
        "Relancer l'export ; si l'erreur persiste, transmettre le nom du pod à {team}.",
    ),
    FailureDescription(
        r"API status: .*Connect to (?P<address>\S+) .*(Connection refused|timed out)",
        "Le job n'a pas pu joindre un service dont il dépend : `{address}`.",
        "Transmettre cette adresse à {team}, puis relancer une fois le service rétabli.",
    ),
    FailureDescription(
        r"API status: .*(Connection refused|timed out)",
        "Le job n'a pas pu joindre un service dont il dépend.",
        "Transmettre l'adresse indiquée dans les détails à {team}, puis relancer une fois le service rétabli.",
    ),
    # answer of the called service
    FailureDescription(
        r"invalid user",
        "Le compte Unix du datalab ou de l'utilisateur technique n'existe pas sur Hadoop.",
        "Faire créer ou corriger ce compte, puis relancer l'export.",
    ),
    FailureDescription(
        r"no job ID in the response",
        "Le service a répondu, mais sans lancer de job.",
        "Transmettre les détails à {team}, puis relancer après correction.",
    ),
    FailureDescription(r"\b(HTTP|answered) 504: ", "Le service n'a pas répondu à temps : il est indisponible ou surchargé.", RETRY_THEN_WARN),
    FailureDescription(
        r"\b(HTTP|answered) 50[23]: ",
        "Le service est indisponible : il est arrêté ou en cours de redémarrage.",
        "Attendre quelques minutes et relancer l'export ; si l'erreur persiste, prévenir {team}.",
    ),
    FailureDescription(
        r"\b(HTTP|answered) 500: ",
        "Le service a rencontré une erreur interne.",
        "Transmettre les détails à {team}, puis relancer après correction.",
    ),
    # the Query Executor is called with the token of the user, the other services with the one stored in Vault
    FailureDescription(
        r"\bQuery Executor answered 40[13]: ",
        "Accès refusé : la session de l'utilisateur a expiré ou ses droits sont insuffisants.",
        "Demander à l'utilisateur de se reconnecter et de refaire son export.",
    ),
    FailureDescription(
        r"\bHTTP 40[13]: ",
        "Accès refusé : le token est invalide, expiré ou sans les droits nécessaires.",
        "Vérifier le token dans Vault, puis relancer l'export.",
    ),
    FailureDescription(
        r"\b(HTTP|answered) 404: ",
        "L'adresse appelée n'existe pas.",
        "Vérifier l'URL du service dans la configuration, puis relancer l'export.",
    ),
    FailureDescription(
        r"\b(HTTP|answered) (400|422): ",
        "Le service a refusé la demande : ses paramètres sont invalides.",
        "Ne pas relancer : corriger la demande côté Cohort360 d'après les détails.",
    ),
    FailureDescription(
        r"\bHTTP 200: ",
        "Le service a renvoyé une réponse inattendue, par exemple une page de maintenance.",
        "Vérifier auprès de {team} si une maintenance est en cours, puis relancer l'export.",
    ),
    # no answer at all
    FailureDescription(r"timed out", "Le service n'a pas répondu à temps : il est indisponible ou surchargé.", RETRY_THEN_WARN),
    FailureDescription(
        r"Connection refused|Failed to resolve|Name or service not known",
        "Le service est injoignable : il est arrêté ou son adresse est incorrecte.",
        "Vérifier l'URL configurée et prévenir {team}.",
    ),
)


def get_team(reason: str) -> str:
    """The team to warn, from the service named in the `[service - step]` prefix of the reason"""
    prefix = re.match(r"\[([^\]]+?) - ", reason)
    return TEAMS.get(prefix.group(1), DEFAULT_TEAM) if prefix else DEFAULT_TEAM


def describe_failure(reason: str) -> str:
    """The explanation of a known failure and what to do about it, empty when the reason matches none"""
    for pattern, explanation, instruction in FAILURE_DESCRIPTIONS:
        match = re.search(pattern, reason, flags=re.IGNORECASE | re.DOTALL)
        if match:
            return f"{explanation} {instruction}".format(team=f"l'équipe {get_team(reason)}", **match.groupdict())
    return ""
