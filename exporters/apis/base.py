import logging
from typing import Literal

import requests
from requests import RequestException
from rest_framework import status

from admin_cohort.http_timeout import HTTP_REQUEST_TIMEOUT
from exporters.apps import ExportersConfig

logger = logging.getLogger(__name__)


class BaseAPI:
    conf_key: Literal["HADOOP_API", "EXPORT_API"]

    def __init__(self):
        self.api_conf = ExportersConfig.THIRD_PARTY_API_CONF.get(self.conf_key)
        self.url = self.api_conf.get("API_URL")
        self.auth_token = self.api_conf.get("AUTH_TOKEN")
        self.task_status_endpoint = self.api_conf.get("TASK_STATUS_ENDPOINT")

    # the ticket asks for an excerpt: a proxy error page can be long
    RESPONSE_EXCERPT_LENGTH = 500

    @classmethod
    def describe_error_response(cls, response: requests.Response) -> str:
        # for error messages: status code and start of the body, readable even when the body is not JSON (e.g. a proxy HTML error page)
        body = response.text
        if len(body) > cls.RESPONSE_EXCERPT_LENGTH:
            body = f"{body[: cls.RESPONSE_EXCERPT_LENGTH]}…"
        return f"HTTP {response.status_code}: {body}"

    def read_job_id(self, response: requests.Response) -> str:
        """The ID of the job the service started, or an error telling why there is none"""
        if response.status_code == status.HTTP_200_OK:
            try:
                job_id = response.json().get("task_id")
            except ValueError:
                job_id = None
            if job_id:
                return job_id
            # a 200 alone would read as a success in the failure email: say what is missing
            raise RequestException(f"no job ID in the response: {self.describe_error_response(response)}", response=response)
        raise RequestException(self.describe_error_response(response), response=response)

    def get_export_logs(self, job_id: str) -> dict:
        params = {"task_uuid": job_id, "return_out_logs": True, "return_err_logs": True}
        response = requests.get(
            url=f"{self.url}{self.task_status_endpoint}",
            params=params,
            headers={"auth-token": self.auth_token},
            timeout=HTTP_REQUEST_TIMEOUT,
        )
        if response.status_code != status.HTTP_200_OK:
            raise RequestException(self.describe_error_response(response), response=response)
        try:
            return response.json()
        except ValueError as e:
            # e.g. a maintenance page served with a 200
            raise RequestException(self.describe_error_response(response), response=response) from e
