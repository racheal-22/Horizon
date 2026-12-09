from django.contrib import admin
from django.urls import include, path

from app.views.superadmin.dashboard import open_principal_view, superadmin_band_students, superadmin_dashboard

superadmin_patterns = (
    [
        path("", superadmin_dashboard, name="dashboard"),
        path("band-students/", superadmin_band_students, name="band_students"),
        path(
            "open-principal/<int:school_id>/",
            open_principal_view,
            name="open_principal_view",
        ),
    ],
    "superadmin",
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("app.urls")),
    path("super-admin-dashboard/", include(superadmin_patterns)),
]
