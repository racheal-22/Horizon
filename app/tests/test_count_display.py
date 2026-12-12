from django.template.loader import render_to_string
from django.test import SimpleTestCase

from app.count_display import count_with_share


class CountDisplayTests(SimpleTestCase):
    def test_scoped_population_and_rounding(self):
        for count, total, display in (
            (40, 200, "40 (20%)"),
            (40, 100, "40 (40%)"),
            (62, 480, "62 (12.92%)"),
            (1, 32, "1 (3.13%)"),
            (0, 80, "0 (0%)"),
        ):
            with self.subTest(count=count, total=total):
                self.assertEqual(count_with_share(count, total), display)

    def test_invalid_populations_preserve_original_value(self):
        for count, total in ((40, 0), (40, None), (40, 39), (40, float("nan")),
                             (1, True), (-1, 10), (1.2, 10), ("85%", 100)):
            with self.subTest(count=count, total=total):
                self.assertEqual(count_with_share(count, total), count)

    def test_teacher_activity_uses_separate_denominators(self):
        context = {
            "working_days": 80, "present_days": 60, "absent_days": 20,
            "attendance_count_total": 80,
            "homework_counts": {"total": 10, "completed": 6, "pending": 4},
            "remedial_groups": [{"subject": "Math", "total": 8, "divisions": [("A", 3), ("B", 5)]}],
        }
        html = render_to_string("teacher/_profile_activity.html", context)
        self.assertIn("<dd>60 (75%)</dd>", html)
        self.assertIn("<dd>20 (25%)</dd>", html)
        self.assertIn("<dd>6 (60%)</dd>", html)
        self.assertIn("<dd>4 (40%)</dd>", html)
        self.assertIn("<dd>10</dd>", html)
        self.assertIn("A <strong>3 (37.5%)</strong>", html)

    def test_teacher_ranking_share_uses_the_filtered_subject_population(self):
        rows = [{"name": "Student 1", "division": "A", "percentage": 65}]
        for evaluated, expected in ((4, "1 (25%)"), (2, "1 (50%)")):
            html = render_to_string("teacher/_ranking.html", {
                "title": "Top 5 Best Students", "rows": rows, "subject": "Science",
                "ranking_evaluated": evaluated,
            })
            self.assertIn(expected, html)

    def test_achievement_examples_show_record_totals_beside_recipient_rates(self):
        from app.views.principal.dashboard import achievement_kpi

        for records, students, eligible, expected in (
            (98, 77, 214, "98 (35.98%)"),
            (1264, 968, 2468, "1,264 (39.22%)"),
            (0, 0, 0, "0"),
        ):
            with self.subTest(records=records):
                card = achievement_kpi("Achievements", records, students, eligible)
                html = render_to_string("principal/_kpis.html", {"kpis": [card]})
                self.assertEqual(card["value"], records)
                self.assertIn(f">{expected}</p>", html)
                self.assertIn(f"{students:,} distinct students", html)
                self.assertIn(f"out of {eligible:,} eligible students", html)
