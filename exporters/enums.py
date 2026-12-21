from enum import Enum, StrEnum

from admin_cohort.types import JobStatus


class ExportTypes(Enum):
    CSV = "csv"
    XLSX = "xlsx"
    HIVE = "hive"

    @staticmethod
    def default() -> str:
        return ExportTypes.CSV.value

    @property
    def allow_download(self) -> bool:
        return self in (ExportTypes.CSV, ExportTypes.XLSX)

    @property
    def allow_to_clean(self) -> bool:
        return self.allow_download


# services named in the failure reasons: `[service - step] cause`
QUERY_EXECUTOR = "Query Executor"
HADOOP_API = "Hadoop API"
DATA_EXPORTER = "DataExporter"
FINALISATION = "Finalisation"


class ExportThirdPartyStep(Enum):
    """Export steps that call a third-party service, used to name the failing step and service
    in failure reasons: `[service - step] cause` (ref #3907).

    Not the whole export flow (ref gestion-de-projet#3065): steps with no third-party call
    (cohort subsets, tables creation, notifications) are not listed.
    """

    # labels are the ones of the ticket (gestion-de-projet#3907); `{job_id}` is filled in when the step fails
    HIVE_DB_CREATION = (HADOOP_API, "création de la base Hive")
    TECHNICAL_USER_RIGHTS = (HADOOP_API, "droits sur la base")
    EXPORT_REQUEST = (DATA_EXPORTER, "lancement du job (POST /yaml)")
    EXPORT_JOB_TRACKING = (DATA_EXPORTER, "suivi du job {job_id} (GET /task_status)")
    # named "Finalisation" as asked in the ticket, although the called service is the Hadoop API
    DATALAB_RIGHTS = (FINALISATION, "droits datalab")

    def __init__(self, service: str, label: str):
        self.service = service
        self.label = label


class APIJobType(StrEnum):
    EXPORT = "export"
    HIVE_DB_CREATE = "hive_db_create"


class APIJobStatus(StrEnum):
    Received = "Received"
    Running = "Running"
    Pending = "Pending"
    NotFound = "NotFound"
    Revoked = "Revoked"
    Retry = "Retry"
    Failure = "Failure"
    FinishedSuccessfully = "FinishedSuccessfully"
    FinishedWithError = "FinishedWithError"
    FinishedWithTimeout = "FinishedWithTimeout"
    flowerNotAccessible = "flowerNotAccessible"


status_mapper = {
    APIJobStatus.Received.value: JobStatus.new,
    APIJobStatus.Pending.value: JobStatus.pending,
    APIJobStatus.Retry.value: JobStatus.pending,
    APIJobStatus.Running.value: JobStatus.started,
    APIJobStatus.FinishedSuccessfully.value: JobStatus.finished,
    APIJobStatus.FinishedWithError.value: JobStatus.failed,
    APIJobStatus.FinishedWithTimeout.value: JobStatus.failed,
    APIJobStatus.flowerNotAccessible.value: JobStatus.failed,
    APIJobStatus.Failure.value: JobStatus.failed,
    APIJobStatus.NotFound.value: JobStatus.failed,
    APIJobStatus.Revoked.value: JobStatus.cancelled,
}

# mapped to `failed` too, but the service only lost track of the job: it may still be running or even have succeeded
LOST_JOB_STATUSES = (APIJobStatus.NotFound.value, APIJobStatus.flowerNotAccessible.value)
