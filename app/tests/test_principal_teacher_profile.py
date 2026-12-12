from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase


class PrincipalTeacherProfileLayoutTests(SimpleTestCase):
    def render_profile(self, *, total, replace=False, principal=True):
        return render_to_string("teacher/_profile.html", {
            "principal_profile": principal,
            "replace_empty_homework": replace,
            "profile_teacher": SimpleNamespace(name="Teacher"),
            "homework_counts": {"total": total, "completed": 0, "pending": total},
            "performance_chart": {"id": "teacher-profile-performance", "title": "Comparison"},
            "teacher_ai_points": [{"text": "Existing summary content"}],
        })

    def test_principal_zero_homework_moves_the_single_summary_before_comparison(self):
        html = self.render_profile(total=0, replace=True)
        self.assertNotIn('id="profile-homework-card"', html)
        self.assertNotIn("No homework is available for this selection.", html)
        self.assertEqual(html.count("pd-ai-summary-card"), 1)
        self.assertEqual(html.count("Existing summary content"), 1)
        self.assertEqual(html.count('id="teacher-profile-performance"'), 1)
        self.assertLess(html.index('id="profile-attendance-card"'), html.index("pd-ai-summary-card"))
        self.assertLess(html.index("pd-ai-summary-card"), html.index('id="profile-performance-card"'))

    def test_principal_homework_with_zero_completions_keeps_the_original_layout(self):
        html = self.render_profile(total=2)
        self.assertIn('id="profile-homework-card"', html)
        self.assertIn('id="profile-homework"', html)
        self.assertEqual(html.count("pd-ai-summary-card"), 1)
        self.assertLess(html.index('id="profile-performance-card"'), html.index("pd-ai-summary-card"))

    def test_teacher_dashboard_retains_its_existing_empty_homework_card(self):
        html = self.render_profile(total=0, principal=False)
        self.assertIn('id="profile-homework-card"', html)
        self.assertIn("No homework is available for this selection.", html)
        self.assertLess(html.index('id="profile-performance-card"'), html.index("pd-ai-summary-card"))
