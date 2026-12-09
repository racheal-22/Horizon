"""Integration helpers for the existing HORIZON application.

The Principal Dashboard uses the existing HORIZON login system.
"""

from django.db import transaction
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_POST

from app.models import User
from app.tasks import sync_school_etl_task


def is_principal(request):
    """Check whether the logged-in user has the Principal role."""

    # Reuse the principal object if dashboard.py has already retrieved it.
    principal = getattr(request, "principal", None)

    if principal:
        return principal.role == "A"

    # Otherwise, check using the logged-in user's session ID.
    user_id = request.session.get("user_id")

    if not user_id:
        return False

    return User.objects.filter(
        id=user_id,
        role="A"
    ).exists()


def logout_url():
    """Return the existing HORIZON logout URL."""

    return reverse("logout")


@require_POST
def trigger_sync_view(request):
    """Queue Arnold/HSCS ETL sync in Celery (Principal role only)."""
    if not is_principal(request):
        return JsonResponse({"error": "Unauthorized"}, status=403)

    school_key = request.POST.get("school", "all")  # "arnolds", "hscs", or "all"

    transaction.on_commit(lambda: sync_school_etl_task.delay(school_key))

    return JsonResponse({
        "message": f"ETL sync ({school_key}) started in the background.",
        "status": "queued",
    })
