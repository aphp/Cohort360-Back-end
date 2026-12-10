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


HADOOP_API = "Hadoop API"
DATA_EXPORTER = "DataExporter"


class ExportThirdPartyStep(Enum):
    """Export steps that call a third-party service, used to name the failing step and service
    in failure reasons: `[service - step] cause` (ref #3907).

    Not the whole export flow (ref gestion-de-projet#3065): steps with no third-party call
    (cohort subsets, tables creation, notifications) are not listed.
    """

    # labels follow the ticket's examples (gestion-de-projet#3907); `{job_id}` is filled in when the step fails
    HIVE_DB_CREATION = (HADOOP_API, "Hive DB creation")
    TECHNICAL_USER_RIGHTS = (HADOOP_API, "rights on the DB")
    EXPORT_REQUEST = (DATA_EXPORTER, "job launch (POST /yaml)")
    EXPORT_JOB_TRACKING = (DATA_EXPORTER, "job {job_id} tracking (GET /task_status)")
    # the ticket names this step "Finalisation": the service to notify is the Hadoop API
    DATALAB_RIGHTS = (HADOOP_API, "finalization, datalab rights")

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
