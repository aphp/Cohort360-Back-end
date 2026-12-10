from requests import RequestException

from exporters.enums import ExportStep


class ExportStepError(RequestException):
    """Failure of an export step, prefixed with the called service and the step: `[service - step] cause` (ref #3907)"""

    def __init__(self, step: ExportStep, cause: RequestException):
        self.step = step
        self.cause = cause
        super().__init__(f"[{step.service} - {step.label}] {cause}", response=cause.response)
