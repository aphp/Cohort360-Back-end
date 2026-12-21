from django.test import SimpleTestCase

from exporters.failure_descriptions import FAILURE_DESCRIPTIONS, describe_failure

LAUNCH = "[DataExporter - lancement du job (POST /yaml)]"
TRACKING = "[DataExporter - suivi du job some-id (GET /task_status)]"
RIGHTS = "[Hadoop API - droits sur la base]"
SUBSET = "[Query Executor - création de la sous-cohorte]"

# (failure reason, start of the expected description)
EXAMPLES = (
    (f"{SUBSET} Aucune donnée à exporter pour la table `note` : la cohorte filtrée est vide", "Aucun patient"),
    (
        f"{TRACKING} status failed (API status: FinishedWithError): CohortNotExist: The cohort '1' does not exist or is empty",
        "La cohorte n'existe pas",
    ),
    # lost jobs: more useful than the HTTP code of the last attempt
    (f"{TRACKING} status unknown after 5 attempts: HTTP 502: Bad Gateway", "Le suivi du job est perdu"),
    (f"{TRACKING} status failed (API status: NotFound)", "Le suivi du job est perdu"),
    (f"{TRACKING} status failed (API status: flowerNotAccessible)", "Le suivi du job est perdu"),
    (f"{TRACKING} status cancelled (API status: Revoked): no cause found in the job logs", "Le job a été annulé"),
    (f"{TRACKING} status failed (API status: FinishedWithTimeout): no cause found in the job logs", "Le job a dépassé"),
    (
        f"{TRACKING} status failed (API status: FinishedWithError): The executor with id 11 exited with exit code 52(JVM OOM).",
        "Le job a manqué de mémoire",
    ),
    (
        f'{TRACKING} status failed (API status: Failure): Error from server (NotFound): pods "some-driver" not found',
        "Le job s'est arrêté brutalement : son pod Kubernetes `some-driver` (driver Spark)",
    ),
    # the unreachable service is not the DataExporter itself
    (
        f"{TRACKING} status failed (API status: FinishedWithError): Export of table 'T' failed "
        "(cause: HttpHostConnectException: Connect to http://catalog.example:8181 failed: Connection refused)",
        "Le job n'a pas pu joindre un service dont il dépend : `http://catalog.example:8181`. Transmettre cette adresse",
    ),
    (
        f"{TRACKING} status failed (API status: Failure): SocketTimeoutException: Read timed out",
        "Le job n'a pas pu joindre un service dont il dépend. ",
    ),
    (f"{RIGHTS} Granting rights did not succeed: chown: invalid user: 'someone'", "Le compte Unix"),
    (f"{LAUNCH} no job ID in the response: HTTP 200: queue is full", "Le service a répondu, mais sans lancer de job"),
    (f"{LAUNCH} HTTP 504: <html>\n<h1>504 Gateway Time-out</h1>\n</html>", "Le service n'a pas répondu à temps"),
    (f"{LAUNCH} HTTP 502: <html>502 Bad Gateway</html>", "Le service est indisponible"),
    (f"{LAUNCH} HTTP 503: Service Unavailable", "Le service est indisponible"),
    (f"{RIGHTS} HTTP 500: Internal Server Error", "Le service a rencontré une erreur interne"),
    (f"{LAUNCH} HTTP 401: Unauthorized", "Accès refusé : le token"),
    (f"{SUBSET} Cohort subset `1` for table `note` has failed: Query Executor answered 403: Forbidden", "Accès refusé : la session de l'utilisateur"),
    (f"{LAUNCH} HTTP 404: Not Found", "L'adresse appelée n'existe pas"),
    (f"{LAUNCH} HTTP 400: invalid yaml", "Le service a refusé la demande"),
    (f"{LAUNCH} HTTP 422: Unprocessable Entity", "Le service a refusé la demande"),
    (f"{RIGHTS} HTTP 200: <html>Service en maintenance</html>", "Le service a renvoyé une réponse inattendue"),
    (f"{RIGHTS} HTTPSConnectionPool(host='some-host', port=443): Read timed out. (read timeout=60.0)", "Le service n'a pas répondu à temps"),
    (f"{LAUNCH} Failed to establish a new connection: [Errno 111] Connection refused", "Le service est injoignable"),
    (f"{LAUNCH} NameResolutionError: Failed to resolve 'some-host' ([Errno -2] Name or service not known)", "Le service est injoignable"),
)


class TestFailureDescriptions(SimpleTestCase):
    def test_known_failures_are_described(self):
        for reason, expected_start in EXAMPLES:
            with self.subTest(reason=reason):
                self.assertTrue(describe_failure(reason).startswith(expected_start), describe_failure(reason))

    def test_each_description_has_an_example(self):
        # an entry never reached is hidden by a more generic one above it, or lacks its example
        described = [describe_failure(reason) for reason, _ in EXAMPLES]
        for failure in FAILURE_DESCRIPTIONS:
            with self.subTest(pattern=failure.pattern):
                # up to the first value taken from the message, e.g. `{pod}`
                start = failure.explanation.split("{")[0]
                self.assertTrue(any(d.startswith(start) for d in described))

    def test_the_explanation_is_followed_by_what_to_do_and_who_to_warn(self):
        explanation = "Le service n'a pas répondu à temps : il est indisponible ou surchargé."
        for step, team in (
            (SUBSET, "ISD"),
            (LAUNCH, "ISD"),
            (RIGHTS, "ISD"),
            # this step calls the Hadoop API too, but another team handles it
            ("[Finalisation - droits datalab]", "SAT"),
            ("[Some new service - some step]", "D&P"),
            ("", "D&P"),
        ):
            with self.subTest(step=step):
                expected = f"{explanation} Relancer l'export ; si l'erreur persiste, prévenir l'équipe {team}."
                self.assertEqual(describe_failure(f"{step} HTTP 504: some body"), expected)

    def test_unknown_failures_have_no_description(self):
        for reason in ("", f"{TRACKING} status failed (API status: FinishedWithError): head of empty array"):
            with self.subTest(reason=reason):
                self.assertEqual(describe_failure(reason), "")
