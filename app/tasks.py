from celery import shared_task
from django.core.cache import cache
from django.core.management import call_command
from django.conf import settings

from app.dashboard_cache import invalidate_dashboard_data


@shared_task(ignore_result=True)
def generate_parent_guidance(key):
    from app.views.parent.ai import generate_career_guidance

    pending_key = f"{key}:pending"
    context = cache.get(pending_key)
    if context is not None:
        try:
            generate_career_guidance(context)
        finally:
            cache.delete(pending_key)


@shared_task(ignore_result=True)
def warm_dashboard_caches():
    """Refresh landing data before its Redis TTL expires."""
    from app.models import PlatformAdmin, School
    from app.views.principal import dataset
    from app.views.superadmin.dashboard import superadmin_data, superadmin_selection

    if not settings.DATASET_CACHE_SECONDS:
        return

    for school_id in School.objects.values_list("id", flat=True).iterator():
        _, active_year = dataset.academic_years(school_id)
        if active_year:
            dataset.load_year(int(active_year), school_id, marks_only=True, refresh=True)

    admins = PlatformAdmin.objects.filter(is_active=True, role="SA")
    for admin_id in admins.values_list("id", flat=True).iterator():
        schools, years, _, selected_year = superadmin_selection(admin_id)
        superadmin_data(admin_id, schools, years, selected_year, refresh=True)


@shared_task(bind=True, max_retries=2)
def sync_school_etl_task(self, school_key="all"):
    """
    Runs Arnold (etl_command) and/or HSCS (etl_hscs) ETL management commands
    in the background and clears stale Redis dataset caches afterward.
    """
    try:
        key = str(school_key).strip().lower()

        if key in ("arnolds", "all"):
            call_command("etl_command")

        if key in ("hscs", "all"):
            call_command("etl_hscs")

    except Exception as exc:
        invalidate_dashboard_data()
        raise self.retry(exc=exc, countdown=30)

    invalidate_dashboard_data()
    warm_dashboard_caches.apply_async(expires=225)
    return {"status": "completed", "school": key}
