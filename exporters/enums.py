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


class ExportStep(Enum):
    """Steps of an export that call a third-party service, named after the export flow (ref gestion-de-projet#3065)"""

    HIVE_DB_CREATION = ("Hadoop API", "export preparation (Hive DB creation)")
    TECHNICAL_USER_RIGHTS = ("Hadoop API", "export preparation (rights for the technical user)")
    EXPORT_REQUEST = ("DataExporter", "export request")
    EXPORT_JOB_TRACKING = ("DataExporter", "export job tracking")
    DATALAB_RIGHTS = ("Hadoop API", "export finalization (rights for the datalab)")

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
