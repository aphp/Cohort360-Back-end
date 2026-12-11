from django.test import SimpleTestCase

from exporters.job_logs import JobLogs


class TestJobLogs(SimpleTestCase):
    # shapes of the DataExporter job logs seen in production, with made-up tables, ids and hosts

    def test_cause_is_the_main_error_and_its_root_cause(self):
        stdout = "\n".join(
            [
                "Job failed with exit code 1, exiting...",
                "26/12/10 00:13:54 ERROR ExportLogger: Export of table 'SOME_TABLE' (cohortid: 123) failed: head of empty array [target_name=...]",
                'Exception in thread "main" fr.aphp.exporter.Exceptions$AtLeastOneTableExportFailed: '
                "Export of table 'SOME_TABLE' (cohortid: 123) failed: head of empty array",
                "\tat org.apache.spark.deploy.SparkSubmit.main(SparkSubmit.scala)",
                "Caused by: java.util.NoSuchElementException: head of empty array",
                "\tat scala.collection.ArrayOps$.head$extension(ArrayOps.scala:233)",
                "Clean temp resources...",
                'configmap "data-exporter-cfg-map" deleted',
            ]
        )
        self.assertEqual(
            JobLogs({"stdout": stdout, "stderr": ""}).failure_cause(),
            "Export of table 'SOME_TABLE' (cohortid: 123) failed: head of empty array (cause: NoSuchElementException)",
        )

    def test_the_last_cause_explains_a_vague_main_error(self):
        stdout = "\n".join(
            [
                'Exception in thread "main" fr.aphp.exporter.Exceptions$AtLeastOneTableExportFailed: '
                "Export of table 'SOME_TABLE' (cohortid: NA) failed: Error occurred while processing GET request",
                "Caused by: org.apache.iceberg.exceptions.RESTException: Error occurred while processing GET request",
                "Caused by: org.apache.hc.client5.http.HttpHostConnectException: Connect to http://catalog.example:8181 failed: Connection refused",
            ]
        )
        self.assertEqual(
            JobLogs({"stdout": stdout}).failure_cause(),
            "Export of table 'SOME_TABLE' (cohortid: NA) failed: Error occurred while processing GET request "
            "(cause: HttpHostConnectException: Connect to http://catalog.example:8181 failed: Connection refused)",
        )

    def test_without_spark_error_the_cause_is_read_from_stderr(self):
        logs = {"stdout": "Driver's pod not found\nClean temp resources...", "stderr": 'Error from server (NotFound): pods "some-driver" not found\n'}
        self.assertEqual(JobLogs(logs).failure_cause(), 'Error from server (NotFound): pods "some-driver" not found')

    def test_an_out_of_memory_exit_is_preferred_to_the_generic_one(self):
        stdout = "Job failed with exit code 1, exiting...\nThe executor with id 11 exited with exit code 52(JVM OOM)."
        self.assertEqual(JobLogs({"stdout": stdout, "stderr": ""}).failure_cause(), "The executor with id 11 exited with exit code 52(JVM OOM).")

    def test_says_so_when_the_logs_tell_nothing(self):
        # e.g. a job killed while running: its logs stop at "Job is running.."
        for logs in ({"stdout": "Job is running..\nJob is running..", "stderr": ""}, {}):
            with self.subTest(logs=logs):
                self.assertEqual(JobLogs(logs).failure_cause(), JobLogs.NO_CAUSE)
