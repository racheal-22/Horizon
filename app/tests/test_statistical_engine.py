from datetime import date
from unittest import TestCase
from unittest.mock import patch

from app.statistical_engine import Comparison, exact_sign_test, interpretations, theil_sen_change
from app.statistical_reports import (
    Scope, achievement, attendance, compare, exam_comparison, exam_trend, historical_outcomes, remedial_comparison,
    selected_students, valid_marks,
)


def roster(first=1, count=3, section="A"):
    return {
        sid: {"id": sid, "class": "5", "division": section, "name": str(sid), "roll": sid}
        for sid in range(first, first + count)
    }


class StatisticalEngineTests(TestCase):
    def test_direction_when_lower_is_better(self):
        comparison = Comparison("Below pass", "Previous", "Current", 20, 10,
                                ((20, 10),) * 8, lower_is_better=True)
        self.assertEqual(interpretations([comparison])[0]["status"], "Significant improvement")

    def test_different_cohorts_are_not_tested_as_matched_students(self):
        previous = {sid: 50 for sid in range(24)}
        current = {sid: 70 for sid in range(24, 48)}
        roster = {sid: {"class": "5", "division": str(sid % 8)} for sid in range(48)}
        comparison = compare("Scores", ("Prior", "Current"), previous, current, roster, roster)
        self.assertEqual(comparison.pairs, ())
        self.assertEqual(interpretations([comparison])[0]["status"], "")
        with self.assertRaises(ValueError):
            compare("Scores", ("Prior", "Current"), previous, current, roster, roster, paired=True)

    def test_raw_count_change_from_zero_has_no_relative_rate_or_significance_label(self):
        note = interpretations([Comparison("Awards", "Prior", "Current", 0, 4,
                                           descriptive=True, unit="count")])[0]
        self.assertIn("4 higher", note["text"])
        self.assertNotIn("%", note["text"])
        self.assertEqual(note["status"], "")

    def test_no_baseline_and_zero_differences_are_distinct(self):
        no_baseline = Comparison("Single snapshot", current_label="Current", current=50, descriptive=True)
        equal = Comparison("Marks", "Prior", "Now", 50, 50, ((50, 50),) * 9)
        a, b = interpretations([no_baseline, equal])
        self.assertEqual(a["status"], "Not applicable")
        self.assertEqual(b["status"], "Insufficient data")
        self.assertIn("percentages were the same", b["text"])

    def test_exact_probability_interval_and_effect(self):
        pairs = tuple((60, 60 + delta) for delta in range(1, 7))
        evidence = exact_sign_test(pairs)
        self.assertEqual(evidence.probability, 2 / 64)
        self.assertEqual(evidence.interval, (1, 6))
        self.assertEqual(evidence.median_change, 3.5)
        self.assertEqual(evidence.observations, 6)

    def test_improvement_decline_and_public_payload(self):
        for previous, current, status in [
            (80, 89, "Significant improvement"), (89, 80, "Significant decline"),
        ]:
            item = Comparison("Average", "Earlier", "Later", previous, current, ((previous, current),) * 7)
            result = interpretations([item])[0]
            self.assertEqual(result["status"], status)
            self.assertIn("9 percentage points", result["text"])
            self.assertEqual(set(result), {"title", "status", "text"})

    def test_nonsignificant_is_distinct_from_missing(self):
        mixed = ((80, 87),) * 5 + ((80, 74),) * 5
        results = interpretations([
            Comparison("Mixed", "Earlier", "Later", 80, 80.5, mixed),
            Comparison("Missing", "Earlier", "Later", None, 89),
        ])
        self.assertEqual(results[0]["status"], "No statistically significant difference")
        self.assertEqual(results[1]["status"], "Insufficient data")
        self.assertNotIn("Earlier was", results[1]["text"])

    def test_holm_correction_and_configurable_alpha(self):
        item = Comparison("Average", "Earlier", "Later", 80, 89, ((80, 89),) * 6)
        self.assertEqual(interpretations([item])[0]["status"], "Significant improvement")
        for result in interpretations([item, item]):
            self.assertEqual(result["status"], "No statistically significant difference")
        self.assertEqual(interpretations([item], 0.01)[0]["status"], "No statistically significant difference")

    def test_theil_sen_with_unequal_exam_intervals_and_an_outlier(self):
        self.assertEqual(theil_sen_change([0, 3, 7, 10, 12], [20, 26, 34, 75, 44]), 24)

    def test_missing_nonfinite_out_of_range_and_ties(self):
        evidence = exact_sign_test(((0, 1), (None, 90), (0, 101), (float("nan"), 90), (60, 60)))
        self.assertEqual(evidence.observations, 1)
        self.assertIsNone(evidence.probability)

    def test_no_inference_for_one_division(self):
        students = roster(count=100)
        comparison = compare("Marks", ("Earlier", "Later"), dict.fromkeys(students, 60),
                             dict.fromkeys(students, 70), students, students, paired=True)
        self.assertEqual(len(comparison.pairs), 1)
        self.assertEqual(interpretations([comparison])[0]["status"], "Insufficient data")

    def test_moving_students_link_divisions(self):
        students = {**roster(), **roster(4, section="B")}
        old_students = dict(students)
        old_students[1] = {**students[1], "division": "B"}
        comparison = compare("Marks", ("Earlier", "Later"), dict.fromkeys(students, 60),
                             dict.fromkeys(students, 70), old_students, students)
        self.assertEqual(comparison.pairs, ())


class OutcomeAdapterTests(TestCase):
    def test_student_subject_pairing_and_strict_chronology(self):
        today = date(2025, 11, 1)
        data = {"exams": {
            1: {"id": 1, "start": date(2025, 8, 1), "name": "First", "exam_type_id": 1},
            2: {"id": 2, "start": today, "name": "Second", "exam_type_id": 1},
            3: {"id": 3, "start": today, "name": "Same day", "exam_type_id": 1},
        }}
        marks = {1: {1: {10: 50, 20: 30}, 2: {10: 80}}, 2: {1: {10: 59, 30: 12}}, 3: {3: {10: 90}}}
        before, after, labels = exam_comparison(data, marks, Scope(exam=2))
        self.assertEqual((before, after, labels), ({1: 50}, {1: 59}, ("First", "Second")))

    def test_trend_uses_same_students_and_subjects_across_four_exams(self):
        students = {sid: student for ix in range(8) for sid, student in roster(1 + 3 * ix, section=str(ix)).items()}
        exams = {
            i: {"id": i, "start": date(2025, 4 + i, 1), "name": f"Exam {i}", "exam_type_id": 1} for i in range(1, 5)
        }
        marks = {i: {sid: {1: 40 + 5 * i, i + 1: 99} for sid in students} for i in exams}
        marks[1][100] = {1: 100}
        comparison = exam_trend({"exams": exams}, marks, students, Scope())
        self.assertEqual((comparison.previous, comparison.current), (45, 60))
        self.assertEqual(len(comparison.trend_changes), 8)
        self.assertEqual(interpretations([comparison])[0]["status"], "Significant improvement")

    def test_absent_ambiguous_and_duplicate_marks(self):
        students = roster()
        students[3]["ambiguous_enrollment"] = True
        row = {"student_id": 1, "exam_id": 1, "subject_master_id": 1,
               "subject": "Science", "type": "Scholastic", "valid_for_statistics": True, "pct": 0}
        data = {"students": students, "records": [
            row, dict(row), {**row, "subject_master_id": 2, "valid_for_statistics": False},
            {**row, "student_id": 2, "pct": 60}, {**row, "student_id": 2, "pct": 66},
            {**row, "student_id": 3, "pct": 100},
        ]}
        marks = valid_marks(data, selected_students(data, Scope()), Scope())
        self.assertEqual(marks[1], {1: {1: 0}})

    def test_year_comparison_matches_tracks_and_exams_not_student_ids(self):
        year = lambda eid, title: {"exams": {eid: {"id": eid, "name": title, "exam_type_id": 3,
                                                 "start": date(2025, 9, 1)}}}
        outcomes = historical_outcomes(
            year(2, "Term I"), year(1, "Term 1"), {2: {4: {1: 73, 2: 99}}},
            {1: {1: {1: 68, 3: 2}}}, roster(4), roster(), Scope(), by_subject=True,
        )
        self.assertEqual(outcomes, {None: ({1: 68}, {4: 73}), 1: ({1: 68}, {4: 73})})

    def test_attendance_deduplicates_days_and_excludes_conflicts(self):
        start, end = date(2025, 8, 1), date(2025, 8, 2)
        rows = [(1, start, "Present", True)] * 2 + [
            (2, start, "Absent", False), (2, start, "Present", True),
            (2, end, "Absent", False), (3, end, "", False),
        ]
        self.assertEqual(attendance(rows, roster(), start, end), ({1: 100, 2: 0}, 50, 1, 2))
        self.assertEqual(attendance([], roster(), start, end), ({}, None, 0, 0))

    def test_achievement_counts_people_once_and_requires_roster(self):
        day = date(2025, 8, 1)
        rows = [{"student_id": 1, "type": "Sports", "date": day}] * 2
        self.assertEqual(achievement(rows, roster(), day, day, "Sports"), ({1: 100, 2: 0, 3: 0}, 1))
        self.assertEqual(achievement(rows, {}, day, day, "Sports"), ({}, 0))
        self.assertEqual(achievement([], roster(), day, day, "Sports"), ({}, 0))

    @patch("app.statistical_reports.RemedialSession.objects.filter")
    def test_remedial_uses_observed_session_dates_and_matching_subjects(self, query):
        day = date(2025, 8, 10)
        students = roster()
        for sid, row in students.items():
            row["enrollment_id"] = sid
        query.return_value.values_list.return_value = [(1, 1, day), (1, 1, day), (2, 2, day)]
        data = {"exams": {
            1: {"id": 1, "name": "Earlier", "start": date(2025, 8, 2)},
            2: {"id": 2, "name": "Later", "start": date(2025, 8, 20)},
        }}
        marks = {1: {1: {1: 30}, 2: {1: 60}}, 2: {1: {1: 50}, 2: {1: 70}}}
        result = remedial_comparison(data, marks, students, 2, 3, Scope())
        self.assertEqual((result.previous, result.current), (30, 50))
        self.assertEqual(query.call_args.kwargs["school_id"], 2)
        self.assertEqual(query.call_args.kwargs["academic_year_id"], 3)
        self.assertIn("several causes", interpretations([result])[0]["text"])
