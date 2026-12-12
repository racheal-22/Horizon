"""Dashboard pages only. Login and logout URLs belong to your existing project."""

from django.shortcuts import redirect
from django.urls import path

from app.views.principal import dashboard as views
from app.views.principal import integration
from app.views.principal.teacher_profile import teacher_profile
from app.views.principal.teacher_performance import teacher_performance

app_name = "principal"

urlpatterns = [
    path("", lambda request: redirect("principal:subject_strength"), name="home"),
    path("student-analysis/", views.student_analysis, name="student_analysis"),
    path("school-analysis/", views.school_analysis, name="school_analysis"),
    path("teacher-profile/", teacher_profile, name="teacher_profile"),
    path("subject-strength/", views.subject_strength, name="subject_strength"),
    path("division-ranking/", views.division_ranking, name="division_ranking"),
    path("examination-analysis/", views.examination_analysis, name="examination_analysis"),
    path("remedial-support/", views.remedial_support, name="remedial_support"),
    path("student-achievements/", views.student_achievements, name="student_achievements"),
    path("teacher-performance/", teacher_performance, name="teacher_performance"),
    path("sync-etl/", integration.trigger_sync_view, name="sync_etl"),
]
