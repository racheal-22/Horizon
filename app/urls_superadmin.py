from django.urls import path
from app.views import superadmin

app_name = "superadmin"

urlpatterns = [
    path("", superadmin.superadmin_dashboard, name="home"),
    path("schools/create/", superadmin.create_school, name="create_school"),
    path("users/create/", superadmin.create_user, name="create_user"),
    path("users/reset-password/", superadmin.reset_user_password, name="reset_user_password"),
    path("etl/trigger/", superadmin.trigger_etl_sync, name="trigger_etl_sync"),
]
