class JobLogs:
    """Finds why a job failed in the logs returned with its status, which run to thousands of lines (ref #3907)"""

    MAIN_ERROR_MARKER = 'Exception in thread "main"'
    CAUSE_MARKER = "Caused by:"
    NO_CAUSE = "no cause found in the job logs"

    def __init__(self, logs: dict):
        self.stdout_lines = [line.strip() for line in (logs.get("stdout") or "").splitlines()]
        self.stderr_lines = [line.strip() for line in (logs.get("stderr") or "").splitlines() if line.strip()]

    def failure_cause(self) -> str:
        # the failing table and the reason, written by the DataExporter itself when its Spark job fails
        main_error = next((line for line in self.stdout_lines if self.MAIN_ERROR_MARKER in line), None)
        if main_error:
            exception_class, message = self.split_exception(main_error.split(self.MAIN_ERROR_MARKER, 1)[1].strip())
            main_message = message or exception_class
            # the last cause is the deepest one, e.g. an unreachable service behind a vague main error
            root_cause = next((line for line in reversed(self.stdout_lines) if line.startswith(self.CAUSE_MARKER)), None)
            if root_cause:
                cause_class, cause_message = self.split_exception(root_cause.removeprefix(self.CAUSE_MARKER).strip())
                # the class alone when its message adds nothing to the main one
                cause = cause_class if not cause_message or cause_message in main_message else f"{cause_class}: {cause_message}"
                return f"{main_message} (cause: {cause})"
            return main_message
        # the job died before Spark could report anything (e.g. its Kubernetes pod disappeared)
        if self.stderr_lines:
            return self.stderr_lines[0]
        exit_lines = [line for line in self.stdout_lines if "exit code" in line]
        if exit_lines:
            # e.g. "The executor with id 11 exited with exit code 52(JVM OOM)" is more telling than "Job failed with exit code 1"
            return next((line for line in exit_lines if "OOM" in line), exit_lines[0])
        return self.NO_CAUSE

    @staticmethod
    def split_exception(text: str) -> tuple[str, str]:
        """`fr.aphp.Exceptions$TableExportFailed: some message` gives (`TableExportFailed`, `some message`)"""
        qualified_class, _, message = text.partition(": ")
        return qualified_class.rsplit(".", 1)[-1].rsplit("$", 1)[-1], message
