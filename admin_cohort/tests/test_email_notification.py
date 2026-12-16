import logging
from smtplib import SMTPException
from unittest import mock
from unittest.mock import MagicMock

from django.conf import settings
from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils.log import AdminEmailHandler

from admin_cohort.emails import EmailNotification
from admin_cohort.tests.tests_tools import TestCaseWithDBs


@override_settings(ADMINS=[("Admin", "admin@backend.fr")], EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AdminErrorEmailSubjectTest(SimpleTestCase):
    def test_subject_is_prefixed_with_environment(self):
        self.assertEqual(settings.EMAIL_SUBJECT_PREFIX, f"[{settings.ENVIRONMENT}] ")
        record = logging.LogRecord("some.logger", logging.ERROR, __file__, 1, "Something broke", None, None)
        AdminEmailHandler().emit(record)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(mail.outbox[0].subject.startswith(f"[{settings.ENVIRONMENT}] ERROR"))


class EmailNotificationTest(TestCaseWithDBs):
    def setUp(self) -> None:
        super().setUp()
        self.recipient_name = "Some ONE"
        self.context = {"recipient_name": self.recipient_name}
        self.email_notif = self.create_email_notif()

    @mock.patch("admin_cohort.emails.EmailNotification.build_email_contents")
    @mock.patch("admin_cohort.emails.EmailNotification.attach_logo")
    def create_email_notif(self, mock_attach_logo: MagicMock, mock_build_email_contents: MagicMock):
        mock_attach_logo.return_value = None
        mock_build_email_contents.return_value = None
        email_notif = EmailNotification(subject="Email subject", to=["some.one@aphp.fr"], html_template="", txt_template="", context=self.context)
        return email_notif

    @mock.patch("admin_cohort.emails.EmailNotification.send")
    @mock.patch("admin_cohort.emails.EmailNotification.attach_logo")
    def test_successfully_push_email_notif(self, mock_attach_logo: MagicMock, mock_send: MagicMock):
        mock_attach_logo.return_value = None
        mock_send.return_value = None
        self.email_notif.push()
        mock_send.assert_called()

    @mock.patch("admin_cohort.emails.EmailNotification.send")
    @mock.patch("admin_cohort.emails.EmailNotification.attach_logo")
    def test_push_email_notif_with_error(self, mock_attach_logo: MagicMock, mock_send: MagicMock):
        mock_attach_logo.return_value = None
        mock_send.side_effect = SMTPException()
        self.email_notif.push()
        mock_send.assert_called()
