from django.test import SimpleTestCase

from exports.serializers import ExportProjectDetailsSerializer


class ExportProjectDetailsSerializerTests(SimpleTestCase):
    valid_data = {
        "title": "Project X",
        "project_leader": "Project leader",
        "start_date": "2026",
        "end_date": "2027",
        "description": "Research description",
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
