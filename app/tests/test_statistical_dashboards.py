from datetime import date
import json
import re
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import Resolver404, resolve, reverse

from app.dashboard_cache import invalidate_dashboard_data
from app.views.principal import dashboard
from app.interpretation_placement import recorded
from app.views.teacher.dashboard import profile_performance_chart
from app.views.parent.dashboard import child_attendance_insight, child_exam_insights
from app.statistical_reports import ReportAccess, Scope, report, restrict_data


@override_settings(DATASET_CACHE_SECONDS=0)
class StatisticalDashboardTests(SimpleTestCase):
    def setUp(self):
        self.year = SimpleNamespace(id=1, name="2025-26", start_date=date(2025, 4, 1),
                                    end_date=date(2026, 3, 31))
        self.principal = SimpleNamespace(school_id=5, school=SimpleNamespace(name="Horizon"), id=9)
        students = {}
        records = []
        for sid in range(1, 25):
            section = chr(ord("A") + (sid - 1) // 3)
            students[sid] = {
                "id": sid, "class": "5", "grade": "5", "division": section, "name": f"Student {sid}",
                "roll": sid, "stream": "", "raw_division": section, "enrollment_id": sid,
                "division_id": ord(section),
            }
            for exam, value in ((1, 30), (2, 51)):
                records.extend({
                    "student_id": sid, "exam_id": exam, "subject_master_id": number, "subject": subject,
                    "subject_assignment_id": 10 * ord(section) + number,
                    "pct": value, "type": "Scholastic", "valid_for_statistics": True,
                } for number, subject in ((1, "Science"), (2, "Mathematics")))
        self.data = {
            "students": students, "records": records, "unmapped_marks": 0, "school_id": 5,
            "exams": {
                1: {"id": 1, "name": "Term 1", "start": date(2025, 8, 1), "exam_type_id": 1},
                2: {"id": 2, "name": "Term 2", "start": date(2025, 12, 1), "exam_type_id": 1},
            },
            "achievements": [], "attendance": {}, "attendance_sessions": [], "att_by_student": {},
            "attendance_daily_by_student": {}, "attendance_totals_by_student": {},
        }
        self.build_year = dashboard.ds.load_year
        for target, result in (
            ("app.views.principal.dashboard.get_logged_in_user", self.principal),
            ("app.views.principal.dashboard.get_school_principal_name", ""),
            ("app.views.principal.dataset.academic_years", ([self.year], "1")),
            ("app.views.principal.dataset.load_year", self.data),
            ("app.statistical_reports.RemedialSession.objects.filter", SimpleNamespace(values_list=lambda *a: [])),
            ("app.views.principal.dashboard._build_5yr_subject_summary", ([], "")),
            ("app.views.principal.dashboard._build_remedial_ai_summary", ([], "")),
            ("app.views.principal.dashboard._collect_division_context", {"evaluated_5_year_window": ""}),
            ("app.views.principal.dashboard._generate_gemini_points", []),
        ):
            mock = patch(target, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)

    def response(self, page, query=None):
        path = reverse("principal:" + page)
        request = RequestFactory().get(path, query or {})
        request.session = {"user_id": self.principal.id, "school_id": self.principal.school_id}
        request.resolver_match = resolve(path)
        return request.resolver_match.func(request)


    def test_removed_principal_route_and_existing_filters(self):
        with self.assertRaises(Resolver404):
            resolve("/principal/statistical-analysis/")
        response = self.response("examination_analysis", {"year": 1, "cls": "5"})
        self.assertContains(response, 'name="year"')
        self.assertContains(response, 'name="cls"')
        for detail in ("p-value", "confidence interval", "sign test"):
            self.assertNotContains(response, detail)

    def test_principal_pages_render_with_existing_templates(self):
        for page in (
            "school_analysis", "student_analysis", "subject_strength", "division_ranking",
            "examination_analysis", "remedial_support", "student_achievements",
        ):
            with self.subTest(page=page):
                self.assertEqual(self.response(page).status_code, 200)
        self.assertNotContains(self.response("school_analysis"), "Statistical Analysis")

    def test_existing_kpi_values_and_chart_payload_are_preserved(self):
        response = self.response("examination_analysis", {"cls": "5", "exam": 2})
        with patch.object(dashboard.dashboard_statistics, "attach"):
            baseline = self.response("examination_analysis", {"cls": "5", "exam": 2})
        values = r'<p class="pd-kv">(.*?)</p>'
        self.assertEqual(re.findall(values, response.content.decode()), re.findall(values, baseline.content.decode()))
        payload = r'<script id="pd-charts" type="application/json">(.*?)</script>'
        self.assertEqual(json.loads(re.search(payload, response.content.decode())[1]),
                         json.loads(re.search(payload, baseline.content.decode())[1]))
        table = r"<table>.*?</table>"
        self.assertEqual(re.findall(table, response.content.decode(), re.S),
                         re.findall(table, baseline.content.decode(), re.S))
        self.assertContains(response, "Significant improvement")
        self.assertContains(response, "21 percentage points")


    def test_destination_rejects_a_metric_from_another_component(self):
        self.assertIsNone(recorded("superadmin.enrolment", "monthly_attendance_rate",
                                   "Attendance", [("Earlier", 70), ("Later", 80)], detail=""))
        self.assertIsNone(recorded("principal.exam.pass_kpi", "exam_mark_average",
                                   "Average", [("Earlier", 70), ("Later", 80)], detail=""))
        note = recorded("principal.exam.pass_kpi", "exam_mark_pass_rate",
                        "Pass rate", [("Earlier", 70), ("Later", 80)], detail="")
        self.assertEqual(note["status"], "")
        self.assertEqual(note["comparison_type"], "recorded")
        self.assertIn("10 percentage points", note["text"])

    def test_inline_principal_page_requires_login(self):
        with patch.object(dashboard, "get_logged_in_user", return_value=None):
            self.assertRedirects(self.response("school_analysis"), reverse("login"), fetch_redirect_response=False)


    def test_principal_notes_match_the_displayed_components(self):
        school = self.response("school_analysis")
        subjects = self.response("subject_strength")
        self.assertContains(school, 'data-metric="overall_student_pass_share" data-component="principal.school.pass_chart"')
        self.assertNotContains(school, "Marks before and after remedial support")
        self.assertContains(subjects, 'data-metric="subject_mark_average" data-component="principal.subject.class_marks"')
        self.assertNotContains(subjects, "across academic years")

    def test_attendance_note_requires_the_chart_student_day_denominators(self):
        self.data["att_by_student"] = {1: {"aug": (1, 1), "sep": (0, 1)}}
        self.data["attendance_daily_by_student"] = {1: [
            {"date": date(2025, 8, 4), "status": "Present", "is_present": True},
            {"date": date(2025, 9, 4), "status": "Absent", "is_present": False},
        ]}
        response = self.response("school_analysis")
        self.assertContains(response, 'data-metric="monthly_attendance_rate" data-component="principal.school.attendance"')
        self.assertContains(response, "1 (100%) present out of 1 recorded student-days")
        self.data["att_by_student"][1]["aug"] = (2, 2)
        mismatch = self.response("school_analysis")
        self.assertContains(mismatch, "Monthly Student Attendance")
        self.assertNotContains(mismatch, 'data-metric="monthly_attendance_rate"')

    def test_different_exam_types_show_recorded_values_without_significance(self):
        self.data["exams"][2]["exam_type_id"] = 9
        response = self.response("examination_analysis", {"cls": "5"})
        self.assertContains(response, "21 percentage points")
        self.assertContains(response, "do not support a like-for-like test")
        self.assertNotContains(response, "Significant improvement")

    def test_incomplete_exam_pair_is_insufficient_even_when_displayed_values_exist(self):
        self.data["records"][0]["valid_for_statistics"] = False
        response = self.response("examination_analysis", {"cls": "5"})
        self.assertContains(response, "21 percentage points")
        self.assertContains(response, "Insufficient data")
        self.assertNotContains(response, "Significant improvement")

    def test_teacher_student_analysis_shares_school_data_and_keeps_filters_in_rankings(self):
        for sid in (22, 23, 24):
            self.data["students"][sid].update({"class": "6", "grade": "6"})
        for row in self.data["records"]:
            if row["subject"] == "Science":
                row["pct"] += row["student_id"]
        years = [SimpleNamespace(id=year, name=f"Year {year}", start_date=date(2025, 4, 1),
                                 end_date=date(2026, 3, 31)) for year in range(6, 0, -1)]
        first = SimpleNamespace(id=9, school_id=5)
        second = SimpleNamespace(id=10, school_id=5)

        def chart_payload(response):
            return json.loads(re.search(
                r'<script id="pd-charts" type="application/json">(.*?)</script>', response.content.decode(),
            )[1])

        def ranks(response):
            return response.content.split(b"teacher-rankings", 1)[1].split(b"</main>", 1)[0]

        with (
            patch("app.views.teacher.dashboard.teacher_logged_in_user",
                  side_effect=lambda request: {9: first, 10: second}[request.session["user_id"]]),
            patch("app.views.teacher.dashboard.linked_teacher") as assignment_access,
            patch("app.views.principal.dataset.academic_years", return_value=(years, "6")),
        ):
            baseline = self.role_page("teacher_dashboard", {"year": "6"}, {"user_id": 9})
            peer = self.role_page("teacher_dashboard", {"year": "6"}, {"user_id": 10})
            self.assertEqual(chart_payload(baseline), chart_payload(peer))
            self.assertEqual(ranks(baseline), ranks(peer))
            self.assertContains(baseline, 'data-component="teacher.analysis.division_chart"')
            self.assertNotContains(baseline, "Pass and below-pass rates")
            self.assertNotContains(baseline, "Statistical Analysis")
            for query in ({"cls": "6"}, {"div": "65"}, {"subject": "Science"}):
                with self.subTest(query=query):
                    filtered = self.role_page("teacher_dashboard", {"year": "6", **query}, {"user_id": 10})
                    self.assertEqual(chart_payload(baseline), chart_payload(filtered))
                    self.assertNotEqual(ranks(baseline), ranks(filtered))
                    card = rb'<div class="teacher-division-chart">.*?(?=<div class="pd-grid pd-g2 teacher-rankings">)'
                    self.assertEqual(re.search(card, baseline.content, re.S)[0],
                                     re.search(card, filtered.content, re.S)[0])
            self.assertContains(baseline, "Year 2")
            self.assertNotContains(baseline, "Year 1")
            self.assertContains(baseline, 'value="6"')
            self.assertContains(baseline, 'value="71"')
            self.assertContains(baseline, "Mathematics")
            self.assertContains(baseline, "Science")
            assignment_access.assert_not_called()

    def role_page(self, name, query, session):
        path = reverse(name)
        request = RequestFactory().get(path, query)
        request.session = session
        return resolve(path).func(request)

    def test_teacher_profile_compares_all_divisions_in_one_exam(self):
        earlier, latest = date(2025, 9, 1), date(2025, 12, 1)
        marks = [
            (1, 11, 1, 101, "A", 50, "Y", 1, earlier),
            (1, 11, 1, 101, "A", 60, "Y", 1, earlier),  # Corrected import.
            (2, 11, 1, 101, "A", 80, "Y", 1, earlier),
            (3, 12, 1, 102, "B", 65, "Y", 1, earlier),
            (4, 13, 1, 103, "C", 75, "Y", 1, earlier),
            (5, 14, 1, 104, "D", 88, "Y", 1, earlier),
            (6, 14, 1, 104, "D", 30, "N", 1, earlier),
            (1, 21, 1, 101, "A", 99, "Y", 2, latest),
        ]
        year = SimpleNamespace(school_id=5)
        selected_class = SimpleNamespace(pk=8)
        subject = SimpleNamespace(name="Mathematics", subject_type="Scholastic")
        with (
            patch("app.views.teacher.dashboard.Mark.objects.filter") as query,
            patch("app.views.teacher.dashboard.Subject.objects.filter") as labels,
        ):
            rows = query.return_value.order_by.return_value.values_list.return_value
            rows.iterator.side_effect = lambda: iter(marks)
            labels.return_value.values_list.return_value = []
            a, b = [
                profile_performance_chart(
                    year, selected_class, subject, [SimpleNamespace(pk=division, division_id=division)], True,
                )[0]
                for division in (101, 102)
            ]
        self.assertEqual(a["cfg"]["data"]["labels"], ["A", "B", "C", "D"])
        self.assertEqual(a["cfg"]["options"], b["cfg"]["options"])
        self.assertEqual(
            [series["data"] for series in a["cfg"]["data"]["datasets"]],
            [[70, None, None, None], [None, 65, 75, 88]],
        )
        self.assertEqual(
            [series["data"] for series in b["cfg"]["data"]["datasets"]],
            [[None, 65, None, None], [70, None, 75, 88]],
        )
        for call in query.call_args_list:
            self.assertEqual(call.kwargs["exam_subject__exam__academic_year"], year)
            self.assertEqual(call.kwargs["student_enrollment__division__class_ref"], selected_class)
            self.assertNotIn("student_enrollment__division_id__in", call.kwargs)


    def test_removed_teacher_panel_falls_back_to_existing_dashboard(self):
        with patch("app.views.teacher.dashboard.teacher_logged_in_user", return_value=self.principal):
            response = self.role_page("teacher_dashboard", {"panel": "statistics"}, {"user_id": 9})
        self.assertContains(response, "Top 5 Best Students")
        self.assertNotContains(response, "Statistical Analysis")


    def test_parent_inline_interpretations_use_only_the_linked_child(self):
        child = SimpleNamespace(pk=1, first_name="Linked", last_name="Child")
        parent = SimpleNamespace(father_name="", mother_name="", father_phone="", mother_phone="")
        other = next(row for row in self.data["records"] if row["student_id"] == 2)
        other.update(subject="Private Subject", subject_master_id=9, pct=99)
        with ExitStack() as stack:
            for name, value in (("get_logged_in_user", self.principal), ("get_parent", parent),
                                ("get_children", [child]), ("get_student_for_year", child),
                                ("get_academic_years", [self.year]),
                                ("_build_parent_data", {"enrollment": SimpleNamespace(student_id=1), "career_context": {},
                                                        "subject_performance_analytics": {"labels": ["Science", "Mathematics"], "scores": [51, 40]},
                                                        "five_year_data": [{"student_id": 1, "academic_year": "2025"},
                                                                           {"student_id": 2, "academic_year": "2024"}]}),
                                ("get_background_career_guidance", (None, None))):
                stack.enter_context(patch(f"app.views.parent.dashboard.{name}", return_value=value))
            response = self.role_page("parent_dashboard",
                                      {"view": "statistics", "child": "2", "academic_year_id": "1"}, {"user_id": 9})
            with patch("app.views.parent.dashboard.child_chart_insights", return_value={}):
                baseline = self.role_page("parent_dashboard", {"academic_year_id": "1"}, {"user_id": 9})
        self.assertContains(response, "Linked")
        self.assertContains(response, 'data-component="parent.graph.subject_chart"')
        self.assertContains(response, "51.0%")
        self.assertNotContains(response, "Attendance across academic years")
        self.assertNotContains(response, "parent-growth-insights")
        for private in ("Private Subject", "Student 2", "99.0%", "Statistical Analysis"):
            self.assertNotContains(response, private)
        payload = rb"window.dashboardData = .*?</script>"
        self.assertEqual(re.search(payload, baseline.content, re.S)[0], re.search(payload, response.content, re.S)[0])



    def test_superadmin_enrolment_stays_descriptive_and_drilldown_scope_is_unchanged(self):
        school = SimpleNamespace(id=5, name="Owned School")
        session = {"platform_admin_id": 7, "role": "SA"}
        prior = SimpleNamespace(id=2, name="2024-25", start_date=date(2024, 4, 1), end_date=date(2025, 3, 31))
        data = {"kpis": {"total_students": 321}, "school_rows": [
            {"id": 5, "name": school.name, "year_label": self.year.name, "student_count": 321, "avg_score": 40.5}
        ],
                "chart_payload": {"achievementChart": {"categories": ["Music", "Sport"],
                                  "datasets": [{"school_name": school.name, "data": [4, 9]}]}},
                "ai_summary": {}, "band_students": {}}
        before = [{"student_id": 1, "date": date(2024, 10, 1), "type": "Music"}] * 2
        now = ([{"student_id": 1, "date": date(2025, 10, 1), "type": "Music"}] * 4
               + [{"student_id": 1, "date": date(2025, 10, 1), "type": "Sport"}] * 9)
        with (
            patch("app.views.superadmin.dashboard.superadmin_selection",
                  return_value=([school], {5: [self.year, prior]}, [self.year.name], self.year.name)),
            patch("app.views.superadmin.dashboard.superadmin_data", return_value=data),
            patch("app.views.principal.dataset.historical_achievements", side_effect=lambda year, school: before if year == 2 else now),
        ):
            response = self.role_page("superadmin:dashboard", {"content": "overview"}, session)
            denied = self.role_page("superadmin:band_students", {"school": 80}, session)
            allowed = self.role_page("superadmin:band_students", {"school": 5, "band": "50-59"}, session)
        enrolment = response.content.split(b"Total No. of Students", 1)[1].split(b"Total No. of Staffs", 1)[0]
        self.assertIn(b"321", enrolment)
        self.assertIn(b"Enrolled across all schools", enrolment)
        self.assertNotIn(b"horizon-insight", enrolment)
        self.assertNotContains(response, "Attendance")
        self.assertContains(response, 'data-component="superadmin.achievement.category_chart"')
        payload = rb'<script id="saChartData" type="application/json">(.*?)</script>'
        self.assertEqual(json.loads(re.search(payload, response.content, re.S)[1]), data["chart_payload"])
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(json.loads(allowed.content), {"students": []})
        self.assertEqual(denied.status_code, 404)

    def test_school_drilldown_counts_follow_filter_without_changing_chart_values(self):
        for row in self.data["records"]:
            if row["student_id"] in (1, 4):
                row["pct"] = 20
        unfiltered = self.response("school_analysis", {"show_below_pass": "1"})
        filtered = self.response("school_analysis", {"show_below_pass": "1", "below_pass_division": "A"})
        self.assertContains(unfiltered, "2 (8.33%) Students")
        self.assertContains(filtered, "1 (33.33%) Students")
        chart_script = rb'<script id="pd-charts" type="application/json">(.*?)</script>'
        charts = json.loads(re.search(chart_script, filtered.content, re.S)[1])
        self.assertEqual(charts, json.loads(re.search(chart_script, unfiltered.content, re.S)[1]))
        pass_chart = next(chart for chart in charts if chart["id"] == "c2")
        self.assertEqual(pass_chart["cfg"]["data"]["datasets"][0]["data"], [22, 2])
        self.assertEqual(pass_chart["countTotals"], [[24, 24]])

    def test_school_achievement_kpi_preserves_records_and_uses_distinct_students_for_share(self):
        row = {"student_id": 1, "type": "Music", "date": date(2025, 8, 1)}
        self.data["achievements"] = [row, row, {**row, "student_id": 4, "type": "New category"}]
        response = self.response("school_analysis")
        self.assertContains(response, "3 (8.33%)")
        self.assertContains(response, '<p class="pd-kv">24</p>', html=True)
        division = self.response("school_analysis", {"cls": "5", "div": "A"})
        self.assertContains(division, "2 (33.33%)")
        script = rb'<script id="pd-charts" type="application/json">(.*?)</script>'
        chart = next(c for c in json.loads(re.search(script, response.content, re.S)[1]) if c["id"] == "c5")
        self.assertEqual(chart["cfg"]["data"]["labels"], ["Music", "New category"])
        self.assertEqual(chart["cfg"]["data"]["datasets"][0]["data"], [2, 1])
        self.assertEqual(chart["countTotals"], [[3, 3]])

    @override_settings(DATASET_CACHE_SECONDS=300, CACHES={
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                    "LOCATION": "achievement-refresh-test"},
    })
    def test_achievement_counts_refresh_when_the_dashboard_cache_is_invalidated(self):
        row = {"student_id": 1, "type": "Music", "date": date(2025, 8, 1)}
        records = [row]
        with (
            patch.object(dashboard.ds, "load_year", self.build_year),
            patch.object(dashboard.ds, "_build_year",
                         side_effect=lambda *args, **kwargs: {**self.data, "achievements": list(records)}),
        ):
            before = self.response("school_analysis")
            records.extend([row, {**row, "student_id": 4}])
            invalidate_dashboard_data()
            after = self.response("school_analysis")
        self.assertContains(before, "1 (4.17%)")
        self.assertContains(after, "3 (8.33%)")

    def test_school_enrolment_and_below_pass_history_use_the_same_scope(self):
        prior = SimpleNamespace(id=2, name="2024-25", start_date=date(2024, 4, 1), end_date=date(2025, 3, 31))
        old = {**self.data,
               "students": {sid: row for sid, row in self.data["students"].items() if sid <= 20},
               "exams": {eid: {**exam, "start": exam["start"].replace(year=2024)}
                         for eid, exam in self.data["exams"].items()},
               "records": [{**row, "pct": 30} for row in self.data["records"] if row["student_id"] <= 20]}
        with (
            patch("app.views.principal.dataset.academic_years", return_value=([self.year, prior], "1")),
            patch("app.views.principal.dataset.load_year", side_effect=lambda year, *a, **kw: old if str(year) == "2" else self.data),
            patch("app.views.principal.dataset.historical_achievements", return_value=[]),
        ):
            response = self.response("school_analysis")
        self.assertContains(response, 'data-component="principal.school.enrolment_kpi"')
        self.assertContains(response, "count was 4 higher (20.0% higher)")
        self.assertContains(response, "20 (100%) of 20 evaluated students were below")
        self.assertContains(response, "0 (0%) of 24 were below")
        self.assertNotContains(response, "Significant improvement")

    def test_division_rank_and_remedial_counts_use_the_previous_comparable_year(self):
        prior = SimpleNamespace(id=2, name="2024-25", start_date=date(2024, 4, 1), end_date=date(2025, 3, 31))
        for row in self.data["records"]:
            row["pct"] += (row["student_id"] - 1) // 3
        old = {**self.data,
               "exams": {eid: {**exam, "start": exam["start"].replace(year=2024)}
                         for eid, exam in self.data["exams"].items()},
               "records": [{**row, "pct": 60 if row["student_id"] <= 3 else 34 - (row["student_id"] - 1) // 3}
                           for row in self.data["records"]]}
        with (
            patch("app.views.principal.dataset.academic_years", return_value=([self.year, prior], "1")),
            patch("app.views.principal.dataset.load_year", side_effect=lambda year, *a, **kw: old if str(year) == "2" else self.data),
        ):
            ranks = self.response("division_ranking", {"cls": 5})
            support = self.response("remedial_support", {"cls": 5})
        self.assertContains(ranks, 'data-component="principal.division.rank_history"')
        self.assertContains(ranks, "move up by 7 places")
        self.assertContains(support, 'data-component="principal.support.student_kpi"')
        self.assertContains(support, "21 (87.5%) of 24 evaluated students flagged")
        self.assertContains(support, "0 (0%) of 24 flagged")

    def test_achievement_category_counts_distinct_students_and_preserves_division_records(self):
        prior = SimpleNamespace(id=2, name="2024-25", start_date=date(2024, 4, 1), end_date=date(2025, 3, 31))
        row = {"id": 1, "student_id": 1, "type": "Music", "title": "Award", "description": "", "date": date(2025, 8, 1)}
        previous = [{**row, "date": date(2024, 8, 1)}]
        current = [row, {**row, "id": 2}, {**row, "id": 3, "type": "Art", "student_id": 4}]
        self.data["achievements"] = current
        previous_data = {**self.data, "achievements": previous}
        with (
            patch("app.views.principal.dataset.academic_years", return_value=([self.year, prior], "1")),
            patch("app.views.principal.dataset.load_year",
                  side_effect=lambda year, *a, **kw: previous_data if str(year) == "2" else self.data),
            patch("app.views.principal.dataset.historical_achievements", return_value=previous),
        ):
            response = self.response("student_achievements", {"cls": "5", "achievement_category": "Music"})
            prior_response = self.response("student_achievements", {"year": 2, "cls": "5"})
            no_awards = self.response("student_achievements", {"cls": "5", "div": "C"})
            unavailable_category = self.response("student_achievements", {"cls": "5", "achievement_category": "Other"})
            division = self.response("student_achievements", {"cls": "5", "div": "A"})
        self.assertContains(response, 'data-component="principal.achievements.total_kpi"')
        self.assertContains(response, "2 (4.17%)")
        self.assertContains(response, "<li>Music</li>", html=True)
        self.assertNotContains(response, "Music: 1 (4.17%) students")
        self.assertContains(response, "2024-25 recorded 1. 2025-26 recorded 2.")
        self.assertContains(no_awards, "0 (0%)")
        self.assertContains(unavailable_category, "3 (8.33%)")
        self.assertContains(division, "2 (33.33%)")
        script = rb'<script id="pd-charts" type="application/json">(.*?)</script>'
        charts = json.loads(re.search(script, response.content, re.S)[1])
        category, divisions = charts
        self.assertEqual(category["cfg"]["data"]["datasets"][0]["data"], [1])
        self.assertEqual(category["countTotals"], [[24]])
        self.assertEqual(divisions["cfg"]["data"]["labels"], ["A"])
        self.assertEqual(divisions["cfg"]["data"]["datasets"][0]["data"], [2])
        self.assertEqual(divisions["countTotals"], [[2]])
        previous_charts = json.loads(re.search(script, prior_response.content, re.S)[1])
        self.assertEqual(previous_charts[1]["cfg"]["data"]["datasets"][0]["data"], [1])
        self.assertNotContains(response, "Significant improvement")

    def test_child_exam_insight_uses_chronology_and_matching_mark_structure(self):
        def exam(name, score, total=100):
            return {"exam_name": name, "exam_total_marks": total, "exam_percentage": score,
                    "exam_types": [{"exam_type": "Written", "total": total}]}
        data = {"enrollment": SimpleNamespace(student_id=1), "subject_wise_marks": [
            {"subject_name": "Science", "exams": [exam("Third", 80), exam("First", 60), exam("Second", 30, 40)]},
        ]}
        calendar = [("First", date(2025, 6, 1), 1), ("Second", date(2025, 8, 1), 1), ("Third", date(2025, 9, 1), 1)]
        with patch("app.views.parent.dashboard.dashboard_data", return_value=calendar):
            notes = child_exam_insights(SimpleNamespace(pk=1), data, 5, 1)
            self.assertEqual(child_exam_insights(SimpleNamespace(pk=2), data, 5, 1), [])
        self.assertEqual([slot for slot, _ in notes], ["parent-exam-0-0"])
        self.assertIn("First was 60.0%. Third was 80.0%", notes[0][1]["text"])
        self.assertEqual(notes[0][1]["status"], "")

    def test_child_attendance_checks_denominator_and_never_queries_a_peer(self):
        prior = SimpleNamespace(id=2, name="2024-25", start_date=date(2024, 4, 1), end_date=date(2025, 3, 31))
        own = SimpleNamespace(pk=1)
        data = {"enrollment": SimpleNamespace(student_id=1), "summary": True, "days_present": 80}
        with (
            patch("app.views.principal.dataset.academic_years", return_value=([self.year, prior], "1")),
            patch("app.views.principal.dataset.historical_attendance_days",
                  side_effect=[{1: (60, 20)}, {1: (80, 20)}, {1: (60, 20)}, {1: (80, 20)}]) as counts,
        ):
            note = child_attendance_insight(own, data, 5, 1)
            mismatch = child_attendance_insight(own, {**data, "days_present": 85}, 5, 1)
            self.assertIsNone(child_attendance_insight(SimpleNamespace(pk=2), data, 5, 1))
        self.assertTrue(all(call.args[1] == 5 and call.args[-1] == [1] for call in counts.call_args_list))
        self.assertEqual(note["status"], "")
        self.assertIn("60 (75%) of 80 recorded days", note["text"])
        self.assertEqual(mismatch["status"], "Insufficient data")

    def test_role_statistics_require_authenticated_session(self):
        for name, query in (
            ("teacher_dashboard", {"panel": "analysis"}),
            ("parent_dashboard", {}),
            ("superadmin:dashboard", {"content": "overview"}),
        ):
            with self.subTest(name=name):
                response = self.role_page(name, query, {})
                self.assertEqual(response.status_code, 302)

    def test_teacher_grants_are_year_division_and_assignment_specific(self):
        grant = ReportAccess("teacher", 9, assignments=((1, ord("A"), 651),))
        filtered = restrict_data(self.data, 1, grant)
        self.assertEqual(set(filtered["students"]), {1, 2, 3})
        self.assertEqual({row["subject_assignment_id"] for row in filtered["records"]}, {651})
        self.assertEqual(restrict_data(self.data, 2, grant)["records"], [])
        self.assertEqual(restrict_data(self.data, 2, grant)["students"], {})

    def test_cache_key_changes_with_role_account_school_and_assignment_grants(self):
        cases = (
            (5, ReportAccess("principal", 9)),
            (5, ReportAccess("superadmin", 9)),
            (6, ReportAccess("superadmin", 9)),
            (5, ReportAccess("teacher", 9, assignments=((1, ord("A"), 651),))),
            (5, ReportAccess("teacher", 10, assignments=((1, ord("A"), 651),))),
            (5, ReportAccess("teacher", 9, assignments=())),
            (5, ReportAccess("parent", 9, student=1)),
            (5, ReportAccess("parent", 9, student=2)),
        )
        with patch("app.statistical_reports.dashboard_data", return_value={}) as cache:
            for school, access in cases:
                report(school, 1, [self.year], self.data, Scope(), ("exam",), access=access)
        self.assertEqual(len({call.args[1] for call in cache.call_args_list}), len(cases))
