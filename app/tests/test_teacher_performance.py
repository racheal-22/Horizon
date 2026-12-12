from datetime import date
from decimal import Decimal
from math import dist
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse

from app.views.principal import teacher_performance as page
from app.views.principal.teacher_colours import perceptual_colour


class TeacherPerformanceTests(SimpleTestCase):
    def test_navigation_defaults_filters_and_year_window(self):
        principal = SimpleNamespace(id=7, school_id=4, school=SimpleNamespace(name="School"))
        years = [SimpleNamespace(id=year, name=str(year), start_date=date(year, 6, 1))
                 for year in range(2027, 2020, -1)]
        divisions = [(1, 10, "1", "", "A"), (2, 10, "1", "", "B"), (3, 20, "2", "", "C")]
        path = reverse("principal:teacher_performance")
        with (
            patch("app.views.principal.dashboard.get_logged_in_user", return_value=principal),
            patch("app.views.principal.dashboard.get_school_principal_name", return_value="Principal"),
            patch.object(page.ds, "academic_years", return_value=(years, "2026")),
            patch.object(page.Division.objects, "filter") as load_divisions,
            patch.object(page, "subject_assignments") as assignments,
            patch.object(page, "division_history", return_value=([], [])) as history,
        ):
            load_divisions.return_value.order_by.return_value.values_list.return_value = divisions
            by_division = {
                1: [(51, 2022, "Art", "Co-Scholastic", None, None, None),
                    (52, 2022, "Maths", "Scholastic", None, None, None)],
                2: [(53, 2022, "Music", "Co-Scholastic", None, None, None)],
                3: [(54, 2022, "Workshop", "Imported category", None, None, None)],
            }
            assignments.side_effect = lambda school, ids: by_division[next(iter(ids))]
            for params, division_ids, expected_division, expected_type in (
                ({}, {1}, "A", "Scholastic"),
                ({"cls": "10", "div": "A", "stype": "Co-Scholastic"}, {1}, "A", "Co-Scholastic"),
                ({"cls": "10", "div": "B", "stype": "Scholastic"}, {2}, "B", "Co-Scholastic"),
                ({"cls": "20", "div": "B", "stype": "Scholastic"}, {3}, "C", "Imported category"),
                ({}, {1}, "A", "Scholastic"),
            ):
                request = RequestFactory().get(path, params)
                request.resolver_match = resolve(path)
                response = request.resolver_match.func(request)
                self.assertEqual(response.status_code, 200)
                assignments.assert_called_with(4, division_ids)
                allowed = by_division[next(iter(division_ids))]
                history.assert_called_with(4, [2022, 2023, 2024, 2025, 2026], division_ids,
                                           [row for row in allowed if row[3] == expected_type])
                self.assertContains(response, f'<option value="{expected_division}" selected>', html=False)
                self.assertContains(response, f'<option value="{expected_type}" selected>', html=False)
                if "Scholastic" not in {row[3] for row in allowed}:
                    self.assertNotContains(response, '<option value="Scholastic"')
                self.assertContains(response, "Subject-wise Teacher Performance")
                self.assertContains(response, "Subject-wise Remedial Support History")
                self.assertContains(response, f'href="{path}"')

    def test_historical_attribution_and_remedial_coverage(self):
        enrollments = [(2022, 1, 1, 11), (2022, 2, 2, 11),
                       (2023, 1, 3, 12), (2023, 2, 4, 12), (2023, 3, 5, 12),
                       (2023, 3, 6, 99)]
        assignments = [(51, 2022, "Math", 10, 4, "Earlier teacher"),
                       (52, 2023, "Math", 20, 4, "Later teacher"),
                       (53, 2023, "Math", 21, 4, "Other teacher"),
                       (54, 2023, "Math", 22, 9, "Other school"),
                       (55, 2022, "English", None, None, None),
                       (56, 2023, "English", 23, 4, "English teacher")]
        assignments = [(*row[:3], "Recorded type", *row[3:]) for row in assignments]
        marks = {(2022, "math"): {1: Decimal("30"), 2: Decimal("20")},
                 (2023, "math"): {1: Decimal("85"), 2: Decimal("60")},
                 (2022, "english"): {1: Decimal("80")}}
        with (
            patch.object(page.StudentEnrollment.objects, "filter") as enrollment_query,
            patch.object(page.Remedial.objects, "filter") as remedial_query,
            patch.object(page, "subject_marks", return_value=marks) as subject_marks,
            patch.object(page, "teacher_palette", return_value={10: "#d3eddf", 23: "#d6e4f8"}),
        ):
            enrollment_query.return_value.order_by.return_value.values_list.return_value.iterator.return_value = enrollments
            remedial_query.return_value.values_list.return_value.distinct.return_value = [(51, 1), (52, 2), (52, 3)]
            performance, remedial = page.division_history(4, [2022, 2023], {11, 12}, assignments)
        self.assertEqual(subject_marks.call_args.args[1], {1: 1, 2: 2, 3: 1, 4: 2})
        self.assertEqual(performance[0]["cells"], [
            {"teacher": "N/A", "rate": Decimal("80")}, page.history_cell("English teacher", None, "#d6e4f8"),
        ])
        self.assertIsNone(performance[0]["change"])
        self.assertEqual(performance[1]["cells"], [
            page.history_cell("Earlier teacher", Decimal("25"), "#d3eddf"), {"teacher": "N/A", "rate": Decimal("72.5")},
        ])
        self.assertEqual((performance[1]["change"], performance[1]["tone"]), ("+47.50%", "positive"))
        self.assertEqual(len(remedial), 1)
        self.assertEqual(remedial[0]["cells"][0]["colour"], performance[1]["cells"][0]["colour"])
        self.assertEqual([cell["rate"] for cell in remedial[0]["cells"]], [Decimal(100), Decimal(50)])
        self.assertEqual((remedial[0]["change"], remedial[0]["tone"]), ("-50.00%", "negative"))

    def test_mark_headings_and_conflicting_duplicate_assessments(self):
        def mark(exam_subject, heading, score, present="Y", assignment=5):
            return (11, exam_subject, heading, 1, assignment, Decimal(score), present)

        query = MagicMock()
        query.order_by.return_value.values_list.return_value.iterator.return_value = [
            mark(20, 1, "20"), mark(20, 1, "70"), mark(21, 1, "70"),
            mark(22, 2, "90"), mark(23, 3, "0", "N"), mark(24, 4, "101"),
            mark(25, 5, "50"), mark(26, 5, "60"), mark(27, 1, "40", assignment=6),
        ]
        with patch.object(page.Mark.objects, "filter", return_value=query):
            scores = page.subject_marks(4, {11: 1}, {5: (2026, "math"), 6: (2026, "math")}, {5})
        self.assertEqual(scores, {(2026, "math"): {1: Decimal("80")}})

    def test_change_in_both_tables_uses_the_earliest_and_latest_valid_percentages(self):
        cases = (
            ("Missing first", [None, 65, 70, 75, 80], "+15.00%", "positive"),
            ("Missing last", [60, 65, 70, 75, None], "+15.00%", "positive"),
            ("Missing both", [None, 65, 70, 60, None], "-5.00%", "negative"),
            ("Equal endpoints", [None, 70, 65, 70, None], "0.00%", "zero"),
            ("Missing intermediate", [60, None, None, 70, 75], "+15.00%", "positive"),
            ("One valid year", [None, 70, None, None, None], None, ""),
            ("No valid years", [None, None, None, None, None], None, ""),
            ("A real zero", [None, 0, None, 10, None], "+10.00%", "positive"),
            ("Invalid percentages", [Decimal("NaN"), 65, 62, 70, 101], "+5.00%", "positive"),
        )
        for name, rates, expected, tone in cases:
            with self.subTest(case=name):
                cells = [
                    None if rate is None and index % 2 == 0 else
                    {"teacher": "Historical teacher", "rate": Decimal(rate) if rate is not None else None}
                    for index, rate in enumerate(rates)
                ]
                row = page.history_row(name, cells)
                self.assertEqual((row["change"], row["tone"]), (expected, tone))
                self.assertEqual(row["cells"], cells)
                html = render_to_string("principal/teacher_performance.html", {
                    "years": [SimpleNamespace(name=str(year)) for year in range(2022, 2027)],
                    "tables": [
                        ("Subject-wise Teacher Performance", [row], ""),
                        ("Subject-wise Remedial Support History", [row], ""),
                    ],
                })
                value = expected if expected is not None else "&mdash;"
                self.assertIn("Subject-wise Teacher Performance", html)
                self.assertIn("Subject-wise Remedial Support History", html)
                self.assertEqual(html.count(f'<span class="pd-teacher-performance-change {tone}">{value}</span>'), 2)

    def test_grouped_headers_and_teacher_colour_are_shared_by_both_tables(self):
        years = [SimpleNamespace(name="2022-23"), SimpleNamespace(name="2023-24")]
        teacher_ids = [901 + 96 * index for index in range(30)]
        assignments = [
            ("1", "", "A", "Scholastic", 2022, f"Subject {index}", pk, "Shared teacher", date(2022, 6, 1))
            for index, pk in enumerate(teacher_ids[:8])
        ] + [
            ("1", "", "B", "Scholastic", 2023, f"Subject {index}", pk, "Other teacher", date(2023, 6, 1))
            for index, pk in enumerate(teacher_ids[7:])
        ]
        with patch.object(page, "school_subjects") as school_subjects:
            rows = school_subjects.return_value.filter.return_value.values_list.return_value
            rows.iterator.side_effect = [iter(assignments), iter(reversed(assignments))]
            colours = page.teacher_palette(4)
            refreshed_colours = page.teacher_palette(4)
        school_subjects.assert_called_with(4)
        self.assertEqual(set(colours), set(teacher_ids))
        self.assertEqual(len(set(colours.values())), len(teacher_ids))
        self.assertEqual(colours, refreshed_colours)
        self.assertGreater(min(
            dist(perceptual_colour(colours[first]), perceptual_colour(colours[second]))
            for first in teacher_ids[:8] for second in teacher_ids[:8] if first < second
        ), .04)
        teacher = page.history_cell("Shared teacher", Decimal("89.50"), colours[901])
        other = page.history_cell("Shared teacher", Decimal("72.20"), colours[997])
        rows = [page.history_row("Maths", [teacher, other])]
        same_teacher = page.history_cell("Shared teacher", Decimal("25"), refreshed_colours[901])
        html = render_to_string("principal/teacher_performance.html", {
            "years": years,
            "tables": [("Subject-wise Teacher Performance", rows, ""),
                       ("Subject-wise Remedial Support History", [page.history_row("Maths", [None, same_teacher])], "")],
        })
        self.assertEqual(html.count('scope="colgroup" colspan="2"'), 4)
        self.assertEqual(html.count('scope="col" rowspan="2"'), 4)
        self.assertEqual(html.count('>Teacher Name</th>'), 4)
        self.assertEqual(html.count('>Percentage</th>'), 4)
        self.assertEqual(html.count(f'style="--history-teacher-colour: {teacher["colour"]}"'), 2)
        self.assertIn('<td class="pd-history-rate">89.50%</td>', html)
        self.assertNotIn("(89.50%)", html)
        self.assertLess(html.index(">Change</th>"), html.index(">2022-23</th>"))
