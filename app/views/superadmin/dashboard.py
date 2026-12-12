from collections import defaultdict
from functools import wraps
from hashlib import sha256

from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.shortcuts import get_object_or_404, redirect, render
from django.db.models import Count, Sum
from django.utils.timezone import localdate

from app.count_display import count_with_share
from app.dashboard_cache import dashboard_data
from app.historical_comparisons import History
from app.models import AcademicYear, Mark, School, Student, StudentAchievement, Teacher, User
from app.interpretation_placement import largest_change, range_points, recorded, recorded_counts
from app.views.principal import dataset as ds
from app.statistical_engine import percentage


GROUP_BY_CLASS = {
    grade.casefold(): group
    for group, grades in ds.ACADEMIC_GROUPS.items()
    for grade in grades
}


def superadmin_required(view_func):
    """Validates Super Admin session state."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        admin_id = request.session.get("platform_admin_id")
        sa_role = request.session.get("sa_role") or request.session.get("role")
        if not admin_id or sa_role != "SA":
            return redirect("login")
        return view_func(request, *args, **kwargs)
    return _wrapped


def _linear_percentile(sorted_vals, percentile):
    if not sorted_vals:
        return 0.0
    pos = (len(sorted_vals) - 1) * percentile
    lower = int(pos)
    upper = min(lower + 1, len(sorted_vals) - 1)
    frac = pos - lower
    return sorted_vals[lower] * (1 - frac) + sorted_vals[upper] * frac


def _compute_iqr_stats(percentages):
    sorted_scores = sorted(percentages)
    q1 = _linear_percentile(sorted_scores, 0.25)
    med = _linear_percentile(sorted_scores, 0.50)
    q3 = _linear_percentile(sorted_scores, 0.75)
    iqr = q3 - q1
    return {
        "q1": round(q1, 2),
        "median": round(med, 2),
        "q3": round(q3, 2),
        "lowerFence": round(q1 - 1.5 * iqr, 2),
        "upperFence": round(q3 + 1.5 * iqr, 2),
    }


def _find_best_academic_year(school, selected_year_name):
    """
    Matches the selected academic year name (case/space-insensitive).
    If that year does not exist for this school, falls back to its active
    academic year or the latest year.
    """
    school_years = list(
        AcademicYear.objects.filter(school=school).order_by("-is_active", "-start_date")
    )
    return _select_academic_year(school_years, selected_year_name)


def _select_academic_year(school_years, selected_year_name):
    target = (selected_year_name or "").strip().lower()
    return next(
        (year for year in school_years if (year.name or "").strip().lower() == target),
        school_years[0] if school_years else None,
    )


def superadmin_selection(admin_id, requested_year=None):
    schools = list(School.objects.filter(sa_id=admin_id).order_by("name", "id"))
    years_by_school = defaultdict(list)
    year_names = set()
    school_ids = [school.id for school in schools]
    years = AcademicYear.objects.filter(school_id__in=school_ids).order_by(
        "-is_active", "-start_date", "id"
    )
    active_name = ""
    for year in years:
        if year.is_active and not active_name:
            active_name = year.name
        years_by_school[year.school_id].append(year)
        year_names.add(year.name)
    year_names = sorted(year_names, reverse=True)[:5]
    if requested_year in year_names:
        selected_year = requested_year
    elif requested_year is None:
        selected_year = year_names[0] if year_names else ""
    else:
        selected_year = active_name or (year_names[0] if year_names else "")

    return schools, years_by_school, year_names, selected_year


def superadmin_data(admin_id, schools, years_by_school, year_name, *, refresh=False, cached_only=False):
    school_scope = ",".join(str(school.id) for school in schools)
    year_scope = [
        (year.id, year.name, year.is_active)
        for school in schools for year in years_by_school[school.id]
    ]
    scope = sha256(repr((admin_id, school_scope, year_scope, year_name)).encode()).hexdigest()
    def build():
        return _build_dashboard(schools, years_by_school, year_name)

    return dashboard_data(
        "superadmin-v8", scope, None if cached_only else build, refresh=refresh,
    )


@never_cache
@require_GET
@superadmin_required
def superadmin_dashboard(request):
    admin_id = request.session["platform_admin_id"]
    requested_year = request.GET.get("year", request.session.get("selected_year", "")).strip()
    content = request.GET.get("content")
    schools, years_by_school, year_names, year_name = superadmin_selection(admin_id, requested_year)
    data = superadmin_data(
        admin_id, schools, years_by_school, year_name,
        cached_only=content not in ("overview", "full"),
    )

    session_values = {
        "sa_role": "SA",
        "is_sa_impersonating": False,
        "school_ids": [school.id for school in schools],
        "selected_year": year_name,
    }
    if data is not None:
        session_values["sa_kpis"] = data["kpis"]
    for key, value in session_values.items():
        if request.session.get(key) != value:
            request.session[key] = value

    owned_school_ids = {school.id for school in schools}
    matched_schools = [
        row for row in data["school_rows"]
        if row["id"] in owned_school_ids and row.get("has_marks")
        and row["year_label"] == year_name and percentage(row["avg_score"])
    ] if data else []
    template = "superadmin/overview.html" if content == "overview" else "superadmin/dashboard.html"
    insights = school_history_insights(admin_id, data, schools, years_by_school, year_name) if data else {}
    if not insights.get("marks") and len({row["name"] for row in matched_schools}) >= 2:
        insight = recorded(
            "superadmin.school.average_chart", "same_year_school_mark_average", "Range of displayed school averages",
            range_points((row["name"], row["avg_score"]) for row in matched_schools),
            detail=f"Lowest and highest among the schools displaying records from {year_name}.",
            outcome="Schools may use different assessments and serve different student populations.",
        )
        if insight:
            insights = {**insights, "marks": [insight]}
    return render(request, template, {
        **({key: data[key] for key in ("kpis", "school_rows", "chart_payload", "ai_summary")} if data else {}),
        "overview_ready": data is not None,
        "history_insights": insights,
        "admin_email": request.session.get("email", "Super Admin"),
        "year_names": year_names,
        "selected_year": year_name,
        "academic_groups": ds.ACADEMIC_GROUPS,
    })


def school_history_insights(admin_id, data, schools, years_by_school, selected_name):
    scope = sha256(repr((admin_id, selected_name, localdate(), [school.id for school in schools],
                         [(year.id, year.start_date, year.end_date) for school in schools
                          for year in years_by_school[school.id]],
                         data["school_rows"], data["chart_payload"].get("achievementChart"))).encode()).hexdigest()
    return dashboard_data("superadmin-historical-insights-v1", scope,
                          lambda: build_school_history(data, schools, years_by_school, selected_name))


def build_school_history(data, schools, years_by_school, selected_name):
    results = {"marks": [], "achievements": []}
    summaries = {row["id"]: row for row in data["school_rows"] if row["year_label"] == selected_name}
    achievement_chart = data["chart_payload"].get("achievementChart", {})
    counts_by_school = defaultdict(list)
    for series in achievement_chart.get("datasets", ()):
        counts_by_school[series["school_name"]].append(dict(zip(achievement_chart["categories"], series["data"])))
    enrolments = []
    for school in schools:
        years = years_by_school[school.id]
        matches = [year for year in years if year.name == selected_name]
        if len(matches) != 1 or school.id not in summaries:
            continue
        year = matches[0]
        history = History(school.id, years, year.id)
        if not history:
            continue
        row = summaries[school.id]
        current = ds.load_year(year.id, school.id, marks_only=True)
        previous_students = history.roster()
        if previous_students and current["students"] and len(current["students"]) == row["student_count"]:
            enrolments.append((history.previous.name, len(previous_students), len(current["students"])))
        marks = [mark for mark in current["records"] if mark["pct"] is not None]
        previous = history.comparable_marks(current, marks, previous_students)
        if previous and row.get("has_marks") and percentage(row["avg_score"]):
            values = ds.student_overall(history.previous_data, {student["id"] for student in previous_students}, previous)
            note = recorded(
                "superadmin.school.history_chart", "school_historical_mark_average", f"{school.name} across academic years",
                history.count_points(ds.avg(list(values.values())), row["avg_score"]),
                detail="Student averages from the same school with matching assessment coverage.",
                outcome="The two years can include different students.",
            )
            if note:
                results["marks"].append(note)

        series = counts_by_school[school.name]
        if len(series) == 1 and sum(series[0].values()):
            counts = history.achievement_counts(None, None, sum(series[0].values()))
            if counts:
                before, now = counts
                if {key: value for key, value in series[0].items() if value} != dict(now):
                    continue
                match = largest_change(before, {key: value for key, value in now.items() if key in before})
                if match:
                    category, old, new = match
                    results["achievements"].append(recorded_counts(
                        "superadmin.achievement.category_chart", "achievement_record_count_by_category",
                        f"{school.name} · {category} award records", history.count_points(old, new),
                        detail="Largest recorded category change for this school in equal reporting windows.",
                        outcome="These are award records, and the opportunities available can differ between years.",
                    ))
    if enrolments and len(enrolments) == len(schools):
        previous_names = {name for name, _, _ in enrolments}
        current_total = sum(new for _, _, new in enrolments)
        if len(previous_names) == 1 and current_total == data["kpis"]["total_students"]:
            results["enrolment"] = recorded_counts(
                "superadmin.school.enrolment_kpi", "authorized_school_enrolment_count", "Recorded enrolment across academic years",
                [(previous_names.pop(), sum(old for _, old, _ in enrolments)), (selected_name, current_total)],
                detail="Uses the same set of authorized schools in both academic years.",
                outcome="These are recorded rosters. Enrolment can still change in an open year.",
            )
    return results


@never_cache
@require_GET
@superadmin_required
def superadmin_band_students(request):
    admin_id = request.session["platform_admin_id"]
    schools, years, _, year_name = superadmin_selection(admin_id, request.GET.get("year"))
    school_id = request.GET.get("school")
    if school_id not in {str(school.id) for school in schools}:
        return JsonResponse({"students": []}, status=404)

    group = request.GET.get("group")
    if group is not None and group not in ds.ACADEMIC_GROUPS:
        return JsonResponse({"students": []}, status=400)

    data = superadmin_data(admin_id, schools, years, year_name)
    band = request.GET.get("band")
    students = data["band_students"].get((int(school_id), band), [])
    if group is not None:
        students = [
            student for student in students
            if GROUP_BY_CLASS.get(student["class_name"].casefold()) == group
        ]
    return JsonResponse({"students": students})


def _build_dashboard(schools, years_by_school, selected_year_name):
    selected_years = {}
    fallback_years = {}
    for school in schools:
        years = years_by_school[school.id]
        selected = _select_academic_year(years, selected_year_name)
        selected_years[school.id] = selected
        fallback_years[school.id] = min(
            (year for year in years if year.is_active and year != selected),
            key=lambda year: year.id,
            default=None,
        )

    school_rows = []
    bar_labels = []
    bar_avgs = []
    bar_years = []
    students_by_school = defaultdict(list)

    total_students_all = 0
    total_staff_all = 0

    for sch in schools:
        ay = selected_years[sch.id]

        teacher_count = Teacher.objects.filter(school=sch, is_delete="N").count()
        if teacher_count == 0:
            teacher_count = User.objects.filter(
                school=sch, role__in=["T", "A"]
            ).count()

        # Exact match on designation='Principal' regardless of is_delete
        principal_teacher = (
            Teacher.objects.filter(
                school_id=sch.id,
                designation__iexact="Principal",
            )
            .order_by("id")
            .first()
        )
        principal_user = (
            User.objects.filter(school_id=sch.id, role="A")
            .order_by("-id")
            .first()
        )
        principal_name = (
            principal_teacher.name.strip()
            if principal_teacher and principal_teacher.name
            else (principal_user.name.strip() if principal_user and principal_user.name else "Unassigned")
        )

        school_avg = 0.0
        student_avgs = {}
        sch_student_count = 0
        used_year_label = ay.name if ay else "N/A"

        if ay:
            D = ds.load_year(ay.id, sch.id, marks_only=True)
            sch_student_count = len(D["students"])
            if sch_student_count == 0:
                sch_student_count = Student.objects.filter(school=sch).count()

            marked = [r for r in D["records"] if r["pct"] is not None]
            sids = set(D["students"].keys())
            student_avgs = ds.student_overall(D, sids, marked)

            # Fallback to active academic year if selected year has 0 marks for this school
            if not student_avgs:
                fallback_ay = fallback_years[sch.id]
                if fallback_ay:
                    D = ds.load_year(fallback_ay.id, sch.id, marks_only=True)
                    sch_student_count = len(D["students"]) or sch_student_count
                    marked = [r for r in D["records"] if r["pct"] is not None]
                    sids = set(D["students"].keys())
                    student_avgs = ds.student_overall(D, sids, marked)
                    used_year_label = fallback_ay.name

            if student_avgs:
                school_avg = round(
                    sum(student_avgs.values()) / len(student_avgs), 1
                )

            for sid, avg_pct in student_avgs.items():
                stu_info = D["students"].get(sid, {})
                pct_val = round(float(avg_pct), 2)
                students_by_school[sch.id].append({
                    "id": sid,
                    "name": stu_info.get("name") or "Unknown",
                    "school_name": sch.name,
                    "class_name": str(stu_info.get("class") or "—").strip(),
                    "division": str(stu_info.get("division") or "—").strip(),
                    "percentage": pct_val,
                })
        else:
            sch_student_count = Student.objects.filter(school=sch).count()

        total_students_all += sch_student_count
        total_staff_all += teacher_count

        bar_labels.append(sch.name)
        bar_avgs.append(school_avg)
        bar_years.append(used_year_label)

        school_rows.append({
            "id": sch.id,
            "name": sch.name,
            "short_name": sch.short_name,
            "principal_name": principal_name,
            "has_principal_account": bool(principal_user),
            "student_count": sch_student_count,
            "staff_count": teacher_count,
            "avg_score": school_avg,
            "has_marks": bool(student_avgs),
            "year_label": used_year_label,
        })

    scored_schools = [r for r in school_rows if r["avg_score"] > 0]
    best_school = (
        max(scored_schools, key=lambda r: r["avg_score"])
        if scored_schools
        else (school_rows[0] if school_rows else None)
    )

    percentage_bands = [
        (91.0, 100.01, "100-91"),
        (81.0, 91.0, "90-81"),
        (71.0, 81.0, "80-71"),
        (61.0, 71.0, "70-61"),
        (51.0, 61.0, "60-51"),
        (41.0, 51.0, "50-41"),
        (31.0, 41.0, "40-31"),
        (21.0, 31.0, "30-21"),
        (11.0, 21.0, "20-11"),
        (0.0, 11.0, "10-0"),
    ]

    band_students = {}
    school_strips = []

    for sch in schools:
        sch_students = students_by_school[sch.id]
        sch_pcts = [s["percentage"] for s in sch_students]
        iqr_stats = _compute_iqr_stats(sch_pcts)

        lower_fence = iqr_stats["lowerFence"]
        upper_fence = iqr_stats["upperFence"]

        band_buckets = {label: [] for _, _, label in percentage_bands}
        for stu in sch_students:
            pct = stu["percentage"]
            if pct > upper_fence:
                outlier_type = "high"
            elif pct < lower_fence:
                outlier_type = "low"
            else:
                outlier_type = "normal"

            stu_entry = {**stu, "outlier_type": outlier_type}
            for low, high, label in percentage_bands:
                if low <= pct < high:
                    band_buckets[label].append(stu_entry)
                    break

        school_bands = []
        for _, _, label in percentage_bands:
            students_in_band = band_buckets[label]
            if not students_in_band:
                continue

            students_in_band.sort(key=lambda x: (-x["percentage"], x["name"].lower()))
            scores_by_group = {}
            for student in students_in_band:
                group = GROUP_BY_CLASS.get(student["class_name"].casefold())
                if group is not None:
                    scores = scores_by_group.setdefault(group, defaultdict(list))
                    scores[student["outlier_type"]].append(student["percentage"])

            band_students[(sch.id, label)] = students_in_band
            school_bands.append({
                "school_id": sch.id,
                "school_name": sch.name,
                "range": label,
                "scores_by_group": scores_by_group,
            })

        school_strips.append({
            "q1": iqr_stats["q1"],
            "median": iqr_stats["median"],
            "q3": iqr_stats["q3"],
            "school_name": sch.name,
            "bands": school_bands,
        })

    # =========================================================
    # 3. STUDENT ACHIEVEMENTS BY CATEGORY (CLUSTERED COLUMN DATA)
    # =========================================================
    achievement_matrix = {}  # {school_id: {category: count}}
    all_categories_set = set()

    for sch in schools:
        ay = selected_years[sch.id]
        sch_counts = defaultdict(int)

        # selected_years resolves the requested year to each school's local year.
        # If that school has the requested year but no awards, keep its counts at zero.
        if ay:
            rows = (
                StudentAchievement.objects.filter(school_id=sch.id, academic_year_id=ay.id)
                .values("type")
                .annotate(total=Count("id"))
            )
            for row in rows:
                category = (row["type"] or "").strip()
                if category:
                    sch_counts[category] += row["total"]
                    all_categories_set.add(category)

        achievement_matrix[sch.id] = sch_counts

    sorted_categories = sorted(all_categories_set, key=str.casefold)
    achievement_datasets = []
    for sch in schools:
        sch_counts = achievement_matrix.get(sch.id, {})
        achievement_datasets.append({
            "school_name": sch.name,
            "achievement_year": selected_years[sch.id].name if selected_years[sch.id] else None,
            "data": [sch_counts.get(cat, 0) for cat in sorted_categories],
        })

    chart_payload = {
        "barChart": {
            "labels": bar_labels,
            "values": bar_avgs,
            "years": bar_years,
        },
        "stripPlot": school_strips,
        "achievementChart": {
            "categories": sorted_categories,
            "datasets": achievement_datasets,
        },
    }

    # =========================================================
    # 4. DYNAMIC AI SUMMARIZER (EVALUATES REMEDIALS < 35% FROM MARK TABLE)
    # =========================================================
    school_metrics = []

    for idx, sch in enumerate(schools):
        # 1. Academic Average (matches bar chart values)
        avg_val = float(bar_avgs[idx]) if idx < len(bar_avgs) and bar_avgs[idx] is not None else 0.0
        q1_val = school_strips[idx]["q1"]
        median_val = school_strips[idx]["median"]

       # 2. Evaluate Remedial Students (< 35%) Directly from `mark` Table
        ay = selected_years[sch.id]
        mark_qs = Mark.objects.filter(school_id=sch.id)
        if ay:
            year_qs = mark_qs.filter(student_enrollment__academic_year_id=ay.id)
            if year_qs.exists():
                mark_qs = year_qs
            else:
                fallback_ay = fallback_years[sch.id]
                if fallback_ay:
                    fb_qs = mark_qs.filter(student_enrollment__academic_year_id=fallback_ay.id)
                    if fb_qs.exists():
                        mark_qs = fb_qs

        # Aggregate total obtained_marks vs total_marks per enrolled student
        student_totals = (
            mark_qs.filter(
                obtained_marks__isnull=False,
                total_marks__gt=0,
            )
            .values("student_enrollment_id")
            .annotate(
                sum_obtained=Sum("obtained_marks"),
                sum_max=Sum("total_marks"),
            )
        )

        evaluated_count = 0
        remedial_count = 0
        for st in student_totals:
            if st["sum_max"] and st["sum_max"] > 0:
                evaluated_count += 1
                pct = (float(st["sum_obtained"]) / float(st["sum_max"])) * 100.0
                if pct < 35.0:
                    remedial_count += 1

        remedial_pct = round((remedial_count / evaluated_count) * 100, 1) if evaluated_count else 0.0

        # 3. Achievements Count & Top Category (matches achievement_matrix)
        sch_ach_map = achievement_matrix.get(sch.id, {})
        ach_total = sum(sch_ach_map.values())
        top_cat = max(sch_ach_map.items(), key=lambda kv: kv[1])[0] if sch_ach_map else "N/A"
        top_cat_count = sch_ach_map.get(top_cat, 0)

        school_metrics.append({
            "id": sch.id,
            "name": sch.name,
            "avg": round(avg_val, 1),
            "median": round(float(median_val), 1),
            "q1": round(float(q1_val), 1),
            "evaluated": evaluated_count,
            "remedial_count": remedial_count,
            "remedial_pct": remedial_pct,
            "ach_total": ach_total,
            "top_cat": top_cat,
            "top_cat_count": top_cat_count,
        })

    ai_summary = {
        "year": selected_year_name or "Active Year",
        "has_comparison": len(school_metrics) >= 2,
    }

    if len(school_metrics) >= 2:
        # --- A. Combined Academics & Remedial Load (< 35%) Synthesis ---
        by_avg = sorted(school_metrics, key=lambda x: x["avg"], reverse=True)
        acad_lead, acad_trail = by_avg[0], by_avg[1]
        avg_diff = round(acad_lead["avg"] - acad_trail["avg"], 1)

        lead_rem = acad_lead["remedial_count"]
        trail_rem = acad_trail["remedial_count"]
        rem_diff = abs(lead_rem - trail_rem)
        lead_share = count_with_share(lead_rem, acad_lead["evaluated"])
        trail_share = count_with_share(trail_rem, acad_trail["evaluated"])

        # Dynamic insight comparing academic rank vs remedial count
        if lead_rem < trail_rem:
            rem_insight = (
                f"Insight: {acad_lead['name']} is not only stronger in overall academics (+{avg_diff}%), "
                f"but also maintains a lower remedial count ({lead_share} vs {trail_share} students, "
                f"{rem_diff} fewer below 35%), showing consistent performance across both top and bottom tiers."
            )
        elif lead_rem > trail_rem:
            rem_insight = (
                f"Insight: Although {acad_lead['name']} leads in overall academics (+{avg_diff}%), "
                f"it carries a higher remedial load ({lead_share} vs {trail_share} students, +{rem_diff} more below 35%) "
                f"than {acad_trail['name']}, indicating a wider performance gap among struggling learners."
            )
        else:
            rem_insight = (
                f"Insight: {acad_lead['name']} leads in overall academics (+{avg_diff}%), while both schools "
                f"have an equal remedial count ({lead_share} vs {trail_share} below 35%)."
            )

        ai_summary["academics_and_remedial"] = {
            "headline": (
                f"{acad_lead['name']} leads in academics ({acad_lead['avg']}% vs {acad_trail['avg']}%)"
                if avg_diff > 0 else
                f"Both schools are tied in academics ({acad_lead['avg']}%)"
            ),
            "lead_name": acad_lead["name"],
            "lead_avg": acad_lead["avg"],
            "lead_remedial": lead_rem,
            "lead_remedial_pct": acad_lead["remedial_pct"],
            "lead_evaluated": acad_lead["evaluated"],
            "trail_name": acad_trail["name"],
            "trail_avg": acad_trail["avg"],
            "trail_remedial": trail_rem,
            "trail_remedial_pct": acad_trail["remedial_pct"],
            "trail_evaluated": acad_trail["evaluated"],
            "insight": rem_insight,
        }

        # --- B. Achievements Comparison ---
        by_ach = sorted(school_metrics, key=lambda x: x["ach_total"], reverse=True)
        ach_lead, ach_trail = by_ach[0], by_ach[1]
        ach_diff = ach_lead["ach_total"] - ach_trail["ach_total"]
        ai_summary["achievements"] = {
            "winner": ach_lead["name"],
            "headline": f"{ach_lead['name']} leads in achievements ({ach_lead['ach_total']:,} vs {ach_trail['ach_total']:,})",
            "reason": (
                f"Recorded +{ach_diff:,} more achievements than {ach_trail['name']}, driven strongly by "
                f"{ach_lead['top_cat']} ({count_with_share(ach_lead['top_cat_count'], ach_lead['ach_total'])} records) alongside broader multi-category participation."
                if ach_diff > 0 else
                f"Both schools recorded {ach_lead['ach_total']:,} achievements in {selected_year_name}."
            ),
        }

    elif len(school_metrics) == 1:
        only = school_metrics[0]
        ai_summary["single"] = (
            f"{only['name']} has an overall average of {only['avg']}%, "
            f"{count_with_share(only['remedial_count'], only['evaluated'])} remedial students (<35% from {only['evaluated']} evaluated), "
            f"and {only['ach_total']:,} recorded achievements."
        )

    kpis = {
        "total_schools": len(schools),
        "total_students": total_students_all,
        "total_staff": total_staff_all,
        "best_school_name": best_school["name"] if best_school else "N/A",
        "best_school_avg": best_school["avg_score"] if best_school else 0.0,
    }

    return {
        "kpis": kpis,
        "school_rows": school_rows,
        "chart_payload": chart_payload,
        "band_students": band_students,
        "ai_summary": ai_summary,
    }


@superadmin_required
def open_principal_view(request, school_id):
    school = get_object_or_404(School, id=school_id, sa_id=request.session["platform_admin_id"])

    principal_user = (
        User.objects.filter(school=school, role="A")
        .order_by("-id")
        .first()
    )
    if not principal_user:
        messages.error(
            request,
            f"No Principal/Admin account (role='A') is configured for {school.name}.",
        )
        return redirect("superadmin:dashboard")

    request.session["user_id"] = principal_user.id
    request.session["name"] = principal_user.name
    request.session["role"] = "A"
    request.session["sa_role"] = "SA"
    request.session["is_sa_impersonating"] = True

    selected_year_name = request.session.get("selected_year")
    ay = _find_best_academic_year(school, selected_year_name)
    if ay:
        request.session["academic_year_id"] = ay.id
        request.session["academic_year_name"] = ay.name

    return redirect("principal:home")
