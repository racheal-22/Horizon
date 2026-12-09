from django.urls import path,include
from app.views.accounts import *
from app.views.parent.dashboard import parent_dashboard, parent_dashboard_chat, parent_guidance
from app.views.teacher.dashboard import teacher_dashboard

urlpatterns = [

    path("", login_page, name="login"),
    path("api/login/", LoginView.as_view(), name="api_login"),
    path("logout/", logout_view, name="logout"),
    path("api/me/", MeView.as_view(), name="me"),
    path("teacher-dashboard/", teacher_dashboard, name="teacher_dashboard"),
    path("parent-dashboard/", parent_dashboard, name="parent_dashboard"),
    path("parent-dashboard/guidance/<str:token>/", parent_guidance, name="parent_guidance"),
    path(
        "parent-dashboard/chat/<int:student_id>/<int:year_id>/",
        parent_dashboard_chat,
        name="parent_dashboard_chat",
    ),
    path("principal/", include(("app.views.principal.urls", "principal"), namespace="principal"))

]
