import requests
from requests import RequestException, Response
from rest_framework import status

from admin_cohort.http_timeout import HTTP_REQUEST_TIMEOUT
from exporters.apis.base import BaseAPI


class HadoopAPI(BaseAPI):
    conf_key = "HADOOP_API"

    def __init__(self):
        super().__init__()
        self.hive_db_path = self.api_conf.get("HIVE_DB_PATH")
        self.hive_user = self.api_conf.get("HIVE_USER")
        self.create_db_endpoint = self.api_conf.get("CREATE_DB_ENDPOINT")
        self.alter_db_endpoint = self.api_conf.get("ALTER_DB_ENDPOINT")

    def create_db(self, name: str, location: str) -> str:
        params = {"name": name, "location": location, "if_not_exists": True}
        response = self.query_hadoop(endpoint=self.create_db_endpoint, params=params)
        return self.read_job_id(response)

    def change_db_ownership(self, location: str, db_user: str) -> None:
        params = {"location": location, "uid": db_user, "gid": "hdfs", "recursive": True}
        response = self.query_hadoop(endpoint=self.alter_db_endpoint, params=params)
        if not status.is_success(response.status_code):
            raise RequestException(self.describe_error_response(response), response=response)
        try:
            result = response.json()
        except ValueError as e:
            raise RequestException(self.describe_error_response(response), response=response) from e
        if result.get("status") != "success" or result.get("ret_code") != 0:
            # HTTP 200, but the API reports that the command failed (e.g. "chown: invalid user")
            raise RequestException(f"Granting rights did not succeed: {result.get('err')}", response=response)

    def query_hadoop(self, endpoint: str, params: dict) -> Response:
        return requests.post(
            url=f"{self.url}{endpoint}",
            params=params,
            headers={"auth-token": self.auth_token},
            timeout=HTTP_REQUEST_TIMEOUT,
        )
