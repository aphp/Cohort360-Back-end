from django.test import SimpleTestCase

from exports.enums import EXECUTION_CONDITIONS_WITH_DETAILS, ExecutionCondition
from exports.models import ExportProjectDetails
from exports.serializers import ExportProjectDetailsSerializer


class ExportProjectDetailsSerializerTests(SimpleTestCase):
    valid_data = {
        "title": "Project X",
        "project_leader": "Project leader",
        "start_date": "2026",
        "end_date": "2027",
        "description": "Research description",
        "execution_condition": ExecutionCondition.RESIDENT_THESIS.value,
    }

    def check_is_valid(self, expected: bool, **data):
        serializer = ExportProjectDetailsSerializer(data={**self.valid_data, **data})
        self.assertEqual(serializer.is_valid(), expected, serializer.errors)
        return serializer

    def test_texts_of_at_least_3_characters_are_accepted_and_trimmed(self):
        for field in ("title", "project_leader"):
            with self.subTest(field=field):
                serializer = self.check_is_valid(True, **{field: "  ABC  "})
                self.assertEqual(serializer.validated_data[field], "ABC")

    def test_texts_shorter_than_3_characters_are_rejected(self):
        for field in ("title", "project_leader"):
            for value in ("AB", "  AB  ", "   ", ""):
                with self.subTest(field=field, value=value):
                    self.check_is_valid(False, **{field: value})

    def test_partial_dates_are_kept_as_entered(self):
        for value in ("2026", "2026-03", "2026-03-15"):
            with self.subTest(value=value):
                serializer = self.check_is_valid(True, start_date=value)
                self.assertEqual(serializer.validated_data["start_date"], value)

    def test_future_dates_are_accepted(self):
        self.check_is_valid(True, start_date="2098-01", end_date="2099-12-31")

    def test_dates_in_another_format_are_rejected(self):
        for value in ("2026/03", "03/2026", "15/03/2026", "2026-3", "26", ""):
            with self.subTest(value=value):
                self.check_is_valid(False, start_date=value)

    def test_dates_with_spaces_or_non_ascii_digits_are_rejected(self):
        for value in ("2026-12- 8", "2026- 3-08", "２０２６", "2026-0٣"):
            with self.subTest(value=value):
                self.check_is_valid(False, start_date=value)

    def test_nonexistent_dates_are_rejected(self):
        for value in ("2026-02-31", "2026-13"):
            with self.subTest(value=value):
                self.check_is_valid(False, start_date=value)

    def test_missing_dates_are_rejected(self):
        for field in ("start_date", "end_date"):
            with self.subTest(field=field):
                serializer = ExportProjectDetailsSerializer(data={k: v for k, v in self.valid_data.items() if k != field})
                self.assertFalse(serializer.is_valid())
                self.assertIn(field, serializer.errors)

    def test_description_is_trimmed(self):
        serializer = self.check_is_valid(True, description="  Some research  ")
        self.assertEqual(serializer.validated_data["description"], "Some research")

    def test_empty_description_is_rejected(self):
        for value in ("", "   "):
            with self.subTest(value=value):
                self.check_is_valid(False, description=value)

    def test_missing_description_is_rejected(self):
        serializer = ExportProjectDetailsSerializer(data={k: v for k, v in self.valid_data.items() if k != "description"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("description", serializer.errors)

    def test_execution_conditions_of_the_list_are_accepted(self):
        for condition in ExecutionCondition:
            if condition not in EXECUTION_CONDITIONS_WITH_DETAILS:
                with self.subTest(condition=condition):
                    self.check_is_valid(True, execution_condition=condition.value)

    def test_unknown_or_empty_execution_condition_is_rejected(self):
        for value in ("unknown", ""):
            with self.subTest(value=value):
                self.check_is_valid(False, execution_condition=value)

    def test_missing_execution_condition_is_rejected(self):
        serializer = ExportProjectDetailsSerializer(data={k: v for k, v in self.valid_data.items() if k != "execution_condition"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("execution_condition", serializer.errors)

    def test_execution_conditions_with_details_are_accepted_and_trimmed(self):
        for condition in EXECUTION_CONDITIONS_WITH_DETAILS:
            with self.subTest(condition=condition):
                serializer = self.check_is_valid(True, execution_condition=condition.value, execution_condition_details="  Internship report  ")
                self.assertEqual(serializer.validated_data["execution_condition_details"], "Internship report")

    def test_execution_conditions_needing_details_without_details_are_rejected(self):
        for condition in EXECUTION_CONDITIONS_WITH_DETAILS:
            for details in ({}, {"execution_condition_details": None}, {"execution_condition_details": ""}, {"execution_condition_details": "   "}):
                with self.subTest(condition=condition, details=details):
                    self.check_is_valid(False, execution_condition=condition.value, **details)

    def test_execution_condition_details_are_rejected_with_other_conditions(self):
        self.check_is_valid(False, execution_condition_details="Internship report")

    def test_empty_execution_condition_details_are_saved_as_none_with_other_conditions(self):
        for value in ("", "   ", None):
            with self.subTest(value=value):
                serializer = self.check_is_valid(True, execution_condition_details=value)
                self.assertIsNone(serializer.validated_data["execution_condition_details"])

    def test_end_date_is_compared_at_the_less_precise_date(self):
        cases = [
            ("2026-03", "2026", True),
            ("2026", "2026-01-01", True),
            ("2026-03-15", "2026-03", True),
            ("2026-03-15", "2026-03-15", True),
            ("2026-03", "2025", False),
            ("2026-03-15", "2026-02", False),
            ("2026-03-15", "2026-03-14", False),
        ]
        for start_date, end_date, expected in cases:
            with self.subTest(start_date=start_date, end_date=end_date):
                self.check_is_valid(expected, start_date=start_date, end_date=end_date)


class ExportProjectDetailsSerializerOutputTests(SimpleTestCase):
    def test_details_without_description_and_execution_condition_are_returned_empty(self):
        # ref #3870: details saved before the description and execution condition existed (filled with empty values by migration 0023)
        details = ExportProjectDetails(title="Project X", project_leader="Project leader", start_date="2026-06-15", end_date="2027-06-15")
        data = ExportProjectDetailsSerializer(details).data
        self.assertEqual(data["description"], "")
        self.assertEqual(data["execution_condition"], "")
        self.assertIsNone(data["execution_condition_details"])
