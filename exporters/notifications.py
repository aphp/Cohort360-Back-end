import re
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from exporters.enums import ExportTypes
from exporters.failure_descriptions import describe_failure

CSV = ExportTypes.CSV.value
HIVE = ExportTypes.HIVE.value
XLSX = ExportTypes.XLSX.value

BASE_CONTEXT = {"contact_email_address": settings.EMAIL_SUPPORT_CONTACT}


def export_received(action: str, export_type: str, **kwargs):
    context = {
        **BASE_CONTEXT,
        "recipient_name": kwargs.get("recipient_name"),
        "retried": kwargs.get("retried"),
        "cohort_id": kwargs.get("cohort_id"),
        "selected_tables": kwargs.get("selected_tables"),
    }
    return {
        "subject": f"[Cohorte {kwargs.get('cohort_id')}] {action}",
        "to": [kwargs.get("recipient_email")],
        "html_template": f"{export_type}_export_received.html",
        "txt_template": f"{export_type}_export_received.txt",
        "context": context,
    }


def export_succeeded(export_type: str, **kwargs):
    subject = f"[Cohorte {kwargs.get('cohort_id')}] Export `{kwargs.get('cohort_name', '')}` terminé"
    context = {
        **BASE_CONTEXT,
        "recipient_name": kwargs.get("recipient_name"),
        "cohort_id": kwargs.get("cohort_id"),
        "selected_tables": kwargs.get("selected_tables"),
        "download_url": f"{settings.FRONTEND_URL}/download/exports/{kwargs.get('export_request_id')}/",
        "database_name": kwargs.get("database_name"),
        "delete_date": (timezone.now().date() + timedelta(days=settings.DAYS_TO_KEEP_EXPORTED_FILES)).strftime("%d %B %Y"),
    }
    return {
        "subject": subject,
        "to": [kwargs.get("recipient_email")],
        "html_template": f"{export_type}_export_succeeded.html",
        "txt_template": f"{export_type}_export_succeeded.txt",
        "context": context,
    }


def export_failed_notif_for_owner(**kwargs):
    subject = f"[Cohorte {kwargs.get('cohort_id')}] Votre demande d'export `{kwargs.get('cohort_name', '')}` n'a pas abouti"
    context = {**BASE_CONTEXT, "recipient_name": kwargs.get("recipient_name"), "cohort_id": kwargs.get("cohort_id")}
    return {
        "subject": subject,
        "to": [kwargs.get("recipient_email")],
        "html_template": "export_failed.html",
        "txt_template": "export_failed.txt",
        "context": context,
    }


def split_failure_reason(reason: str) -> dict[str, str]:
    """Splits `[service - step] HTTP 504: details` for the email layout; a missing part is left empty.

    A status code found further in the message (`status unknown after 5 attempts: HTTP 502: ...`,
    `Query Executor answered 504: ...`) is shown too, but the details then keep the whole sentence.
    """
    step_match = re.match(r"\[[^\]]+\]", reason)
    step = step_match.group() if step_match else ""
    details = reason[len(step) :].lstrip()
    code = re.search(r"\b(?:HTTP|answered) (\d{3})(?=: )", details)
    if code and code.start() == 0:
        details = details[code.end() + 2 :]
    return {"error_step": step, "error_code": f"HTTP {code.group(1)}" if code else "", "error_details": details.strip()}


def export_failed_notif_for_admins(**kwargs):
    # `error_message` is kept: the templates are deployed separately (ops) and may still use it
    reason = kwargs.get("error_message") or ""
    context = {
        **BASE_CONTEXT,
        **kwargs,
        **split_failure_reason(reason),
        "error_description": describe_failure(reason),
        "recipient_name": "Admin",
    }
    # same environment prefix as Django's error emails to ADMINS, to tell at a glance whether it is urgent
    subject = f"{settings.EMAIL_SUBJECT_PREFIX}Demande d'export échouée"
    if kwargs.get("cohort_id"):
        subject = f"{subject} - Cohorte {kwargs['cohort_id']}"
    return {
        "subject": subject,
        "to": [a[1] for a in settings.ADMINS],
        "html_template": "export_failed_admins.html",
        "txt_template": "export_failed_admins.txt",
        "context": context,
    }


def csv_export_received(**kwargs):
    return export_received(action=f"Demande d'export `{kwargs.get('cohort_name', CSV)}` reçue", export_type=CSV, **kwargs)


def hive_export_received(**kwargs):
    return export_received(action="Demande reçue de transfert en environnement Jupyter", export_type=HIVE, **kwargs)


def csv_export_succeeded(**kwargs):
    return export_succeeded(export_type=CSV, **kwargs)


def hive_export_succeeded(**kwargs):
    return export_succeeded(export_type=HIVE, **kwargs)


EXPORT_RECEIVED_NOTIFICATIONS = {
    CSV: csv_export_received,
    HIVE: hive_export_received,
    XLSX: csv_export_received,  # XLSX and CSV use the same email template
}

EXPORT_SUCCEEDED_NOTIFICATIONS = {
    CSV: csv_export_succeeded,
    HIVE: hive_export_succeeded,
    XLSX: csv_export_succeeded,  # XLSX and CSV use the same email template
}
