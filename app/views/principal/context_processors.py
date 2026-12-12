"""Values every page needs: navigation, the page name for the header, principal name and school name."""
from django.urls import reverse

from app.views.principal import integration


NAV = [
    ("student_analysis", "Student Analysis", "Student Analysis"),

    ("subject_strength", "Subject Strength", "Class & Division Analysis"),
    ("division_ranking", "Division Ranking", "Class & Division Analysis"),
    ("examination_analysis", "Examination Analysis", "Class & Division Analysis"),
    ("remedial_support", "Remedial Support", "Class & Division Analysis"),
    ("student_achievements", "Student Achievements", "Class & Division Analysis"),
    ("teacher_performance", "Teacher Performance", "Class & Division Analysis"),

    ("school_analysis", "School Analysis", "School Analysis"),
    ("teacher_profile", "Teacher Profile", "Teacher Profile"),
]


def layout_context(request):

    match = getattr(request, "resolver_match", None)

    current = match.url_name if match else ""
    ns = match.namespace if match else ""

    groups = []
    page_name = ""

    for key, label, group in NAV:

        if not groups or groups[-1]["name"] != group:

            groups.append({
                "name": group,
                "items": [],
                "active": False,
            })

        is_active = key == current

        groups[-1]["items"].append({
            "label": label,
            "url": reverse(f"{ns}:{key}" if ns else key),
            "active": is_active,
        })

        if is_active:

            groups[-1]["active"] = True
            page_name = label

    return {
        "nav_groups": groups,
        "page_name": page_name,
        "logout_url": integration.logout_url(),
    }


def layout(request):

    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {}

    return layout_context(request)
