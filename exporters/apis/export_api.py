import logging
from io import BytesIO
from uuid import UUID

import requests
import yaml
from requests import RequestException

from admin_cohort.http_timeout import HTTP_REQUEST_TIMEOUT
from exporters.apis.base import BaseAPI


logger = logging.getLogger(__name__)


class ExportAPI(BaseAPI):
    conf_key = "EXPORT_API"

    def __init__(self):
        super().__init__()
        self.required_table = "Patient"
        self.export_csv_path = self.api_conf.get("EXPORT_CSV_PATH")
        self.export_xlsx_path = self.api_conf.get("EXPORT_XLSX_PATH")
        self.disable_data_translation = self.api_conf.get("DISABLE_DATA_TRANSLATION")

    def launch_export(self, export_id: UUID, params: dict) -> str:
        try:
            yaml_data = yaml.dump(params, default_flow_style=False, sort_keys=False)
            yaml_file = BytesIO(yaml_data.encode("utf-8"))
        except yaml.YAMLError as e:
            logger.error(f"Export[{export_id}] Error generating the yaml config from export params")
            raise e
        response = requests.post(
            url=f"{self.url}/yaml",
            files={"yaml_file": ("yaml_file.yaml", yaml_file, "application/x-yaml")},
            headers={"auth-token": self.auth_token},
            timeout=HTTP_REQUEST_TIMEOUT,
        )
        try:
            return self.read_job_id(response)
        except RequestException as e:
            logger.exception(f"Export[{export_id}] Error launching export: {e}")
            raise
