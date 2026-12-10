from requests import RequestException

from exporters.enums import ExportThirdPartyStep


class ExportThirdPartyError(RequestException):
    """Failure of an export step, prefixed with the called service and the step: `[service - step] cause` (ref #3907)"""

    def __init__(self, step: ExportThirdPartyStep, cause: RequestException, **details: str):
        self.step = step
        self.cause = cause
        super().__init__(f"[{step.service} - {step.label.format(**details)}] {cause}", response=cause.response)
