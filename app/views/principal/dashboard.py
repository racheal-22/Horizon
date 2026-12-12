"""One function per page. Each reads validated filters, asks dataset.py for the data and returns a context.

Empty selections show an explanatory message instead of fake numbers: `empty` is the reason text.
"""
import os
import re
import statistics
from collections import defaultdict
from functools import wraps

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required

from app.views.principal import integration
from app.count_display import count_with_share
from app.views.principal import dataset as ds
from app.views.principal.context_processors import layout_context
from app.views.principal import statistics as dashboard_statistics
from app.models import (Parent, Student, User, Teacher, BehaviourAnalysis,
    AcademicYear,
    Class,
    Division,
    Subject,
)
from statistics import pstdev
from app.views.parent.dashboard import (
    get_achievements as get_parent_achievements,
    get_enrollment,
    get_library_data,
    get_project_data,
    get_remedial_data,
    get_subject_growth_journey,
)

from app.views.principal.division_ai_summary import (
    _collect_division_context,
    _generate_gemini_points,
)

def get_logged_in_user(request):

    user_id = request.session.get("user_id")

    if not user_id:
        return None

    return User.objects.select_related("school").filter(
        id=user_id,
        role="M"
    ).first()


def login_required(view):
    """Authenticate using the existing HORIZON session."""

    @wraps(view)
    def inner(request, *a, **k):

        # Check whether the logged-in user is a Principal
        user = get_logged_in_user(request)

        if not user:
            return redirect("login")

        request.principal = user
        request.principal_user = user


        return view(request, *a, **k)

    return inner


PALETTE = ["#5b8dee", "#2da87a", "#d4865a", "#8b5cf6", "#dc2626", "#85b0f5", "#0ea5a4", "#a3a3a3"]
PASS, HIGH = settings.PASS_MARK, settings.HIGH_SCORE


# ---------------------------------------------------------------- helpers

def _base(request, subject_type=False, require_class=False, school_analysis=False, *, marks_only=False):

    school_id = request.principal.school_id
    years, active = ds.academic_years(school_id)
    F = ds.Filters(request.GET, active, years, subject_type)

    D = ds.load_year(F.year, school_id, marks_only=marks_only) if F.year else {
        "students": {}, "exams": {}, "records": [], "attendance": {},
        "att_by_student": {}, "attendance_daily_by_student": {},
        "attendance_totals_by_student": {}, "attendance_sessions": [],
        "achievements": [], "subject_key": "", "unmapped_marks": 0,
    }

    classes = ds.class_names(D)
    valid_classes = [str(c).strip() for c in classes]

    if require_class:
        if F.cls not in valid_classes:
            F.cls = "1" if "1" in valid_classes else (
                valid_classes[0] if valid_classes else ""
            )
    elif F.cls not in valid_classes:
        F.cls = ""

    # Determine which grades are eligible for stream filtering.
    if school_analysis:
        selected_group = request.GET.get("group", "").strip()

        stream_grades = (
            ["11", "12"]
            if selected_group == "High School"
            else []
        )
    else:
        selected_class = str(F.cls).strip()

        stream_grades = (
            [selected_class]
            if selected_class in ("11", "12")
            else []
        )

    # Get streams only from the selected academic year's dataset.
    streams = (
        ds.stream_names(D, grades=stream_grades)
        if stream_grades
        else []
    )

    show_stream_filter = bool(streams)

    # Remove invalid or unavailable stream selections.
    if not show_stream_filter or F.stream not in streams:
        F.stream = ""

    # Store stream grade scope for records_for().
    F.stream_grades = stream_grades if show_stream_filter else None

    # Apply stream and eligible grades while deriving divisions.
    class_students = ds.students_in(
        D,
        cls=F.cls,
        stream=F.stream,
        grades=F.stream_grades
    )

    divs = sorted({
        s["division"]
        for s in class_students
        if s.get("division")
    })

    if F.div not in divs:
        F.div = ""

    stu = ds.students_in(
        D,
        cls=F.cls,
        div=F.div,
        stream=F.stream,
        grades=F.stream_grades
    )

    if F.student not in {s["id"] for s in stu}:
        F.student = None

    ctx = {
        "F": F,
        "years": years,
        "classes": classes,
        "divs": divs,
        "streams": streams,
        "show_stream_filter": show_stream_filter,
        "students": stu if (F.cls and F.div) else [],
        "subject_types": ds.SUBJECT_TYPES if subject_type else None,
        "pass_mark": PASS,
        "high_mark": HIGH,
        "exam_list": sorted(
            D["exams"].values(),
            key=lambda e: (e["start"] is None, e["start"], e["id"])
        )
    }

    return D, F, ctx


def kpi(label, value, sub="", tone=""):
    return {"label": label, "value": "—" if value is None else value, "sub": sub, "tone": tone}



def achievement_kpi(label, records, recipients, eligible, *, class_name=None):
    scope = f" in Class {class_name}" if class_name else ""
    card = kpi(label, records, f"{records:,} achievement records recorded{scope}.")
    card["display_value"] = count_with_share(recipients, eligible, display_count=f"{records:,}")
    card["coverage"] = (
        f"{recipients:,} distinct students with at least one recorded achievement, "
        f"out of {eligible:,} eligible students."
    )
    return card


def bar(labels, sets, stacked=False, horizontal=False,
        y_max=100, y_title="Average %"):

    return {
        "type": "bar",

        "data": {
            "labels": labels,
            "datasets": [
                {
                    "label": n,
                    "data": v,
                    "backgroundColor": PALETTE[i % len(PALETTE)],
                    "borderRadius": 6
                }
                for i, (n, v) in enumerate(sets)
            ]
        },

        "options": {
            "indexAxis": "y" if horizontal else "x",

            "scales": {
                ("x" if horizontal else "y"): {
                    "min": 0,
                    **({"max": y_max} if y_max is not None else {}),
                    "beginAtZero": True,
                    "title": {
                        "display": True,
                        "text": y_title
                    },
                    "ticks": {
                        "precision": 0
                    }
                },

                ("y" if horizontal else "x"): {
                    "stacked": stacked
                }
            },

            "plugins": {
                "legend": {
                    "display": len(sets) > 1
                }
            }
        }
    }



def line(labels, sets, title="Average %"):
    return {"type": "line", "data": {"labels": labels, "datasets": [
        {"label": n, "data": v, "borderColor": PALETTE[i % len(PALETTE)], "backgroundColor": PALETTE[i % len(PALETTE)],
         "tension": .3, "spanGaps": True, "pointRadius": 4} for i, (n, v) in enumerate(sets)]},
        "options": {"scales": {"y": {"min": 0, "max": 100, "title": {"display": True, "text": title}}},
                    "plugins": {"legend": {"display": len(sets) > 1}}}}


def donut(labels, values, colors):
    return {"type": "doughnut", "data": {"labels": labels, "datasets": [{"data": values, "backgroundColor": colors}]},
            "options": {"cutout": "62%", "plugins": {"legend": {"position": "bottom"}}}}


def chart(cid, title, sub, cfg, tall=False):
    return {"id": cid, "title": title, "sub": sub, "cfg": cfg, "tall": tall}


def finish(request, page, template, ctx, D, F, **extra):
    if D["unmapped_marks"]:

        ctx.setdefault("notes", []).append(
            f"{D['unmapped_marks']} mark rows could not be matched to a subject and were left out of every figure.")
    ctx.update(extra)

    layout = layout_context(request)

    principal = getattr(request, "principal", None)

    layout["school_name"] = (
        principal.school.name
        if principal and principal.school_id
        else ""
    )

    # Get the principal's name from the Teacher table
    layout["principal_name"] = get_school_principal_name(principal)

    ctx.update(layout)

    ctx["page"] = page
    ctx["chart_data"] = [c.copy() for c in ctx.get("charts", [])]
    dashboard_statistics.attach(ctx, D, F, page, principal.school_id)
    return render(request, template, ctx)


def empty_reason(F, recs, D):
    if not D["students"]:
        return "No students found for this academic year."
    if not recs:
        if F.stype:
            return f"No {F.stype} marks found for this selection. Try another Subject Type or clear the filter."
        return "No marks found for this selection."
    return ""


def by_subject_division(recs, D):
    """{(subject, division): [pct]} with the division read from the student row."""
    out = defaultdict(list)
    for r in recs:
        if r["pct"] is not None:
            out[(r["subject"], D["students"][r["student_id"]]["division"])].append(r["pct"])
    return out


# ---------------------------------------------------------------- School Analysis
@login_required
def school_analysis(request):
    D, F, ctx = _base(request, school_analysis=True)

    GROUPS = ds.ACADEMIC_GROUPS

    selected_group = request.GET.get("group", "").strip()
    if selected_group not in GROUPS:
        selected_group = ""

    # Only show stream filter for High School AND when streams exist in the selected academic year
    high_school_streams = (
        ds.stream_names(D, grades=["11", "12"])
        if selected_group == "High School"
        else []
    )
    show_stream_filter = bool(high_school_streams)

    if not show_stream_filter or F.stream not in high_school_streams:
        F.stream = ""

    F.stream_grades = ["11", "12"] if show_stream_filter else None

    ctx["streams"] = high_school_streams
    ctx["show_stream_filter"] = show_stream_filter
    ctx["show_group_filter"] = True
    ctx["groups"] = GROUPS
    ctx["selected_group"] = selected_group

    group_classes = GROUPS.get(selected_group, [])

    stu = ds.students_in(
        D,
        cls=F.cls,
        div=F.div,
        stream=F.stream,
        grades=F.stream_grades,
    )

    # Apply selected group
    if group_classes:
        stu = [
            s for s in stu
            if str(s["class"]).strip() in group_classes
        ]

    if F.student:
        stu = [s for s in stu if s["id"] == F.student]

    sids = {s["id"] for s in stu}

    # The KPI measures student participation. The category chart measures award records.
    selected_achievements = [a for a in D["achievements"] if a["student_id"] in sids]
    achieving_students = {a["student_id"] for a in selected_achievements}

    recs = ds.records_for(D, F)
    recs = [
        r for r in recs
        if r["student_id"] in sids
    ]

    marked = [r for r in recs if r["pct"] is not None]

    overall = ds.student_overall(D, sids, marked)
    passed = sum(1 for v in overall.values() if v >= PASS)
    below_pass = sum(1 for v in overall.values() if v < PASS)


    # All students in the selected academic year and group
    all_students = ds.students_in(
        D,
        "",
        "",
        stream=F.stream,
        grades=F.stream_grades,
    )

    if group_classes:
        all_students = [
            s for s in all_students
            if str(s["class"]).strip() in group_classes
        ]

    # Calculate classes available for the selected group
    classes_for_group = (
        list(group_classes)
        if group_classes
        else ds.class_names(D)
    )

    all_student_ids = {s["id"] for s in all_students}


    all_marked_records = [
        r for r in D["records"]
        if r["pct"] is not None
        and r["student_id"] in all_student_ids
    ]

    # Calculate each student's overall average
    all_student_overall = ds.student_overall(
        D,
        all_student_ids,
        all_marked_records
    )



    # ==========================================
    # CLASS-WISE STUDENT PERFORMANCE STRIP PLOT
    # Interactive student-level data points
    # ==========================================

    def linear_percentile(values, percentile):
        values = sorted(values)

        if not values:
            return None

        position = (len(values) - 1) * percentile
        lower = int(position)
        upper = min(lower + 1, len(values) - 1)

        fraction = position - lower

        return (
            values[lower] * (1 - fraction)
            + values[upper] * fraction
        )

    class_strip_data = []

    if selected_group:

        for class_name in classes_for_group:

            # Collect student-level overall averages
            class_students = []

            for sid, average in overall.items():

                student = D["students"].get(sid)

                if (
                    student
                    and str(student["class"]).strip()
                    == str(class_name).strip()
                ):

                    class_students.append({
                        "id": sid,
                        "name": str(student.get("name") or "Unknown"),
                        "class": str(student.get("class") or ""),
                        "division": str(student.get("division") or "N/A"),
                        "percentage": float(average)
                    })

            if not class_students:
                continue

            # Calculate quartiles using linear interpolation
            values = [
                student["percentage"]
                for student in class_students
            ]

            q1 = linear_percentile(values, 0.25)
            q3 = linear_percentile(values, 0.75)

            iqr = q3 - q1

            lower_fence = q1 - (1.5 * iqr)
            upper_fence = q3 + (1.5 * iqr)



            # ==========================================
            # GROUP STUDENTS BY PERCENTAGE RANGE
            # AND IQR OUTLIER STATUS
            # ==========================================

            percentage_ranges = [
                (91, 101, "91–100%"),
                (81, 91, "81–90%"),
                (71, 81, "71–80%"),
                (61, 71, "61–70%"),
                (51, 61, "51–60%"),
                (41, 51, "41–50%"),
                (31, 41, "31–40%"),
                (21, 31, "21–30%"),
                (11, 21, "11–20%"),
                (0, 11, "0–10%"),
            ]

            # Store students by percentage range
            range_students = {
                label: []
                for _, _, label in percentage_ranges
            }

            for student in class_students:

                average = student["percentage"]

                # Determine IQR outlier status
                if average < lower_fence:
                    category = "Low Outlier"

                elif average > upper_fence:
                    category = "High Outlier"

                else:
                    category = "Normal"

                # Find the student's percentage range
                for lower, upper, label in percentage_ranges:

                    if lower <= average < upper:

                        student_data = {
                            "id": student["id"],
                            "name": student["name"],
                            "class": student["class"],
                            "division": student["division"],
                            "percentage": round(average, 2),
                            "category": category
                        }

                        range_students[label].append(student_data)

                        break


            bands = []
            for _, _, label in percentage_ranges:
                students = range_students[label]
                if students:
                    bands.append({
                        "range": label,
                        "range_average": round(
                            sum(student["percentage"] for student in students) / len(students), 1
                        ),
                        "students": sorted(students, key=lambda student: student["name"].lower()),
                    })

            if bands:
                class_strip_data.append({"class_name": str(class_name), "bands": bands})

    ctx["show_class_strip"] = bool(
        selected_group and class_strip_data
    )

    ctx["class_strip_data"] = class_strip_data




    # Prepare the below-pass student table
    below_pass_students = []

    for sid, average in all_student_overall.items():
        if average < PASS:
            student = D["students"].get(sid)

            if student:
                below_pass_students.append({
                    "id": sid,
                    "name": student["name"],
                    "cls": student["class"],
                    "div": student["division"],
                    "average": average,
                })
    # Class and Division filters for Students Requiring Support

    below_pass_classes = classes_for_group

    below_pass_divisions = sorted({
        str(s["division"])
        for s in all_students
        if s.get("division")
    })

    selected_below_pass_class = request.GET.get(
        "below_pass_class", ""
    ).strip()

    selected_below_pass_division = request.GET.get(
        "below_pass_division", ""
    ).strip()

    # Apply class filter
    if selected_below_pass_class:
        below_pass_students = [
            student for student in below_pass_students
            if str(student["cls"]) == selected_below_pass_class
        ]

    # Apply division filter
    if selected_below_pass_division:
        below_pass_students = [
            student for student in below_pass_students
            if str(student["div"]) == selected_below_pass_division
        ]

    # Available divisions based on selected class
    below_pass_divisions = sorted({
        str(s["division"])
        for s in all_students
        if s.get("division")
        and (
            not selected_below_pass_class
            or str(s["class"]) == selected_below_pass_class
        )
    })

    # Sort students by average percentage (lowest to highest)
    below_pass_students.sort(
        key=lambda x: x["average"]
    )

    ctx["below_pass_classes"] = below_pass_classes
    ctx["below_pass_divisions"] = below_pass_divisions
    ctx["selected_below_pass_class"] = selected_below_pass_class
    ctx["selected_below_pass_division"] = selected_below_pass_division

    # Prepare the passed-student table
    pass_students = []

    for sid, average in all_student_overall.items():
        if average >= PASS:
            student = D["students"].get(sid)

            if student:
                pass_students.append({
                    "id": sid,
                    "name": student["name"],
                    "cls": student["class"],
                    "div": student["division"],
                    "average": average,
                })

    # Separate class filter for passed students

    pass_classes = classes_for_group

    pass_divisions = sorted({
        str(student["division"])
        for student in all_students
        if student.get("division") is not None
    })

    selected_pass_class = request.GET.get(
        "pass_class", ""
    ).strip()

    selected_pass_division = request.GET.get(
        "pass_division", ""
    ).strip()

    # Apply class filter
    if selected_pass_class:
        pass_students = [
            student for student in pass_students
            if str(student["cls"]) == selected_pass_class
        ]

    # Apply division filter
    if selected_pass_division:
        pass_students = [
            student for student in pass_students
            if str(student["div"]) == selected_pass_division
        ]

    # Available divisions based on selected class
    pass_divisions = sorted({
        str(s["division"])
        for s in all_students
        if s.get("division")
        and (
            not selected_pass_class
            or str(s["class"]) == selected_pass_class
        )
    })

    # Sort passed students by average percentage (highest to lowest)
    pass_students.sort(
        key=lambda x: x["average"],
        reverse=True
    )

    ctx["pass_students"] = pass_students
    ctx["pass_classes"] = pass_classes
    ctx["pass_divisions"] = pass_divisions
    ctx["selected_pass_class"] = selected_pass_class
    ctx["selected_pass_division"] = selected_pass_division
    ctx["show_pass_students"] = request.GET.get("show_pass_students") == "1"
    # Prepare the high-scorer student table (75% and above)
    high_scorers = []

    for sid, average in all_student_overall.items():
        if average >= 75:
            student = D["students"].get(sid)

            if student:
                high_scorers.append({
                    "id": sid,
                    "name": student["name"],
                    "cls": student["class"],
                    "div": student["division"],
                    "average": average,
                })

    # Class filter for high scorers

    high_scorer_classes = classes_for_group

    selected_high_scorer_class = request.GET.get(
        "high_scorer_class", ""
    ).strip()

    if selected_high_scorer_class:
        high_scorers = [
            student for student in high_scorers
            if str(student["cls"]) == selected_high_scorer_class
        ]

    # Division filter for high scorers
    high_scorer_divisions = sorted({
        str(student["division"])
        for student in all_students
        if student.get("division") is not None
    })

    selected_high_scorer_division = request.GET.get(
        "high_scorer_division", ""
    ).strip()

    if selected_high_scorer_division:
        high_scorers = [
            student for student in high_scorers
            if str(student["div"]) == selected_high_scorer_division
        ]

    # Available divisions based on selected class
    high_scorer_divisions = sorted({
        str(s["division"])
        for s in all_students
        if s.get("division")
        and (
            not selected_high_scorer_class
            or str(s["class"]) == selected_high_scorer_class
        )
    })

    # Sort high-scoring students by average percentage (highest first)
    high_scorers.sort(
        key=lambda x: x["average"],
        reverse=True
    )

    ctx["high_scorers"] = high_scorers
    ctx["high_scorer_classes"] = high_scorer_classes
    ctx["high_scorer_divisions"] = high_scorer_divisions
    ctx["selected_high_scorer_class"] = selected_high_scorer_class
    ctx["selected_high_scorer_division"] = selected_high_scorer_division
    ctx["show_high_scorers"] = request.GET.get("show_high_scorers") == "1"
    evaluated_by_group = defaultdict(int)
    for sid in all_student_overall:
        student = D["students"].get(sid)
        if student:
            cls, div = str(student["class"]), str(student["division"])
            for key in {("", ""), (cls, ""), ("", div), (cls, div)}:
                evaluated_by_group[key] += 1
    for name, cls, div in (
        ("below_pass", selected_below_pass_class, selected_below_pass_division),
        ("pass", selected_pass_class, selected_pass_division),
        ("high_scorers", selected_high_scorer_class, selected_high_scorer_division),
    ):
        ctx[f"{name}_evaluated"] = evaluated_by_group[cls, div]
    att = defaultdict(lambda: [0, 0])
    for sid in sids:
        for m, (p, w) in D["att_by_student"].get(sid, {}).items():
            att[m][0] += p
            att[m][1] += w
    att_pct = round(sum(v[0] for v in att.values()) * 100 / sum(v[1] for v in att.values()), 1) if att and sum(v[1] for v in att.values()) else None
    ctx["empty"] = empty_reason(F, marked, D)
    ctx["kpis"] = [
    kpi("Total Students", len(stu), "Total number of students enrolled in the school"),

    achievement_kpi(
        "No. of Achievements across all categories",
        len(selected_achievements), len(achieving_students), len(sids),
    ),

    kpi(
        "No of Students Requiring Remedial",
        below_pass,
        f"Students with an overall average below {PASS}% who may need additional support",
        "warning"
    ),

    kpi(
        "Overall Pass Percentage",
        f"{round(passed * 100 / len(overall), 1)}%" if overall else None,
        f"Percentage of students with an overall average of {PASS}% or above",
        "good"
    ),
    ]
    if overall:
        ctx["kpis"][2]["count_total"] = len(overall)
        ctx["kpis"][2]["coverage"] = f"Of {len(overall):,} students with marks"
        ctx["kpis"][3]["coverage"] = f"{count_with_share(passed, len(overall))} of {len(overall):,} students with marks"

    ctx["below_pass_students"] = below_pass_students
    ctx["show_below_pass"] = request.GET.get("show_below_pass") == "1"
    charts = []
    if not ctx["empty"]:
        cl = (
        group_classes
        if group_classes
        else (ds.class_names(D) if not F.cls else [F.cls])
        )

        by_cls = defaultdict(list)
        for r in marked:
            by_cls[D["students"][r["student_id"]]["class"]].append(r["pct"])
        labels = [c for c in cl if c in by_cls]
        charts.append(chart("c1", "Average Marks Across Classes", "Compare the average marks of students in each class",
                            bar(labels, [("Average %", [ds.avg(by_cls[c]) for c in labels])])))
        pass_n = passed
        charts.append(chart("c2", "Students Who Passed and Those Below the Pass Mark", f"Shows the proportion of students who scored 35% or above and those who scored below 35%.",
                            donut(["Pass", "Below pass"], [pass_n, len(overall) - pass_n], ["#2da87a", "#dc2626"])))
        charts[-1]["countTotals"] = [[len(overall)] * 2]
        by_exam = defaultdict(list)
        for r in marked:
            by_exam[r["exam_id"]].append(r["pct"])
        ex = [e for e in ctx["exam_list"] if e["id"] in by_exam]
        charts.append(chart("c3", "Student Performance Across Examinations", "Track how the school's average marks change from one examination to another.",
                            line([e["name"] for e in ex], [("Average %", [ds.avg(by_exam[e["id"]]) for e in ex])])))
        ctx["insights"] = school_insights(overall)


    if att:
         months, vals = ds.attendance_series(att)
         charts.append(chart("c4", "Monthly Student Attendance", "See the percentage of students attending school each month and identify changes in attendance.", line([m.title() for m in months], [("Attendance %", vals)], "Attendance %")))
         ctx["attendance_note_context"] = (sids, att)


    # ==========================================
    # ACHIEVEMENTS COUNT BY CATEGORY
    # ==========================================

    achievement_counts = defaultdict(int)

    for achievement in selected_achievements:
        category = str(achievement.get("type") or "Unspecified").strip()
        achievement_counts[category] += 1

    if achievement_counts:

        # Sort categories by achievement count (highest first)
        sorted_achievements = sorted(
            achievement_counts.items(),
            key=lambda item: item[1],
            reverse=True
        )

        achievement_labels = [
            category for category, count in sorted_achievements
        ]

        achievement_values = [
            count for category, count in sorted_achievements
        ]

        charts.append(chart(
            "c5",
            "Achievements by Category",
            "Number of student achievements recorded in each category.",
            bar(
                achievement_labels,
                [("Achievement Count", achievement_values)],
                y_max=None,
                y_title="Count"
            )
        ))
        charts[-1]["countTotals"] = [[len(selected_achievements)] * len(achievement_values)]
        charts[-1]["countTooltip"] = {"title": "Category", "value": "Value"}


    # ==========================================
    # CLASS-WISE REMEDIAL STUDENT PERFORMANCE
    # ==========================================

    remedial_by_class = defaultdict(list)

    for sid, average in all_student_overall.items():

            # Include only students below the pass percentage
        if average < PASS:

            student = D["students"].get(sid)

            if student:
                class_name = str(student["class"]).strip()

                if class_name:
                    remedial_by_class[class_name].append(average)

    # Keep classes in natural class order
    remedial_labels = [
        cls for cls in classes_for_group
        if cls in remedial_by_class
    ]

    remedial_values = [
        ds.avg(remedial_by_class[cls])
        for cls in remedial_labels
    ]

    if remedial_labels:

        charts.append(chart(
            "c6",
            "Class-wise Remedial Performance",
            f"Average overall percentage of students scoring below {PASS}% in each class.",
            bar(
                remedial_labels,
                [("Average %", remedial_values)],
                y_max=100,
                y_title="Average %"
            )
        ))


    ctx["charts"] = charts
    ctx["enable_pass_rate_drilldown"] = True
    ctx["school_history_source"] = (sids, marked, overall, selected_achievements)
    return finish(request, "School Analysis", "principal/school_analysis.html", ctx, D, F)


def school_insights(overall):
    out = []
    if overall:
        below = sum(1 for v in overall.values() if v < PASS)
        high = sum(1 for v in overall.values() if v >= HIGH)
        if high or below:
            out.append(("High scorers", f"{count_with_share(high, len(overall))} of {len(overall)} students average {HIGH}% or more."))
        if below:
            out.append(("Below pass", f"{count_with_share(below, len(overall))} students average below {PASS}%."))
    return out


# ---------------------------------------------------------------- Subject Strength

@login_required
def subject_strength(request):

    D, F, ctx = _base(
        request,
        subject_type=True,
        require_class=True,
        marks_only=True,
    )

    if not F.cls and ctx["classes"]:
        F.cls = ctx["classes"][0]
        ctx["divs"] = ds.division_names(D, F.cls)

    # ------------------------------------------
    # SUBJECT TYPES AVAILABLE IN SELECTED CLASS
    # ------------------------------------------

    class_student_ids = {
        s["id"]
        for s in ds.students_in(D, F.cls)
    }

    class_subject_types = sorted({
        str(r.get("type") or "").strip()
        for r in D["records"]
        if (
            r["student_id"] in class_student_ids
            and str(r.get("type") or "").strip()
        )
    })

    # Pass only the selected class's subject types
    # to the Subject Type dropdown.
    ctx["subject_types"] = class_subject_types

    # Clear the previously selected subject type
    # if it is not available in the newly selected class.
    if F.stype not in class_subject_types:
        F.stype = ""

    recs = [
        r for r in ds.records_for(D, F)
        if r["pct"] is not None
    ]

    ctx["empty"] = empty_reason(F, recs, D)

    table_hl, table_bw, charts, kpis = [], [], [], []
    selected_strip_subject = ""

    if not ctx["empty"]:

        sd = by_subject_division(recs, D)

        subjects = sorted({s for s, _ in sd})
        divs = sorted({d for _, d in sd})

        avgs = {
            k: ds.avg(v)
            for k, v in sd.items()
        }


        # ==========================================
        # GROUP MARKS BY STUDENT, SUBJECT AND DIVISION
        # ==========================================

        from collections import defaultdict
        from statistics import pstdev

        student_subject_marks = defaultdict(list)

        for r in recs:

            student = D["students"].get(r["student_id"])

            if not student:
                continue

            division = student["division"]

            key = (
                r["subject"],
                division,
                r["student_id"]
            )

            student_subject_marks[key].append(r["pct"])


        # ==========================================
        # CALCULATE EACH STUDENT'S SUBJECT AVERAGE
        # ==========================================

        student_averages = defaultdict(list)

        for (subject, division, student_id), marks in student_subject_marks.items():

            student_avg = sum(marks) / len(marks)

            student_averages[(subject, division)].append({
                "student_id": student_id,
                "average": student_avg
            })

        # ==========================================
        subject_strip_data = {}

        for subject in subjects:

            division_data = []

            for division in divs:

                values = student_averages.get(
                    (subject, division), []
                )

                if not values:
                    continue

                averages = [
                    item["average"] for item in values
                ]

                # Calculate quartiles and IQR
                sorted_averages = sorted(averages)

                q1 = statistics.quantiles(
                    sorted_averages,
                    n=4,
                    method="inclusive"
                )[0] if len(sorted_averages) >= 2 else sorted_averages[0]

                q3 = statistics.quantiles(
                    sorted_averages,
                    n=4,
                    method="inclusive"
                )[2] if len(sorted_averages) >= 2 else sorted_averages[0]

                iqr = q3 - q1

                lower_limit = q1 - (1.5 * iqr)
                upper_limit = q3 + (1.5 * iqr)

                # Prepare student-level values
                students = []

                for item in values:

                    student = D["students"].get(
                        item["student_id"], {}
                    )

                    mark = round(item["average"], 2)

                    if mark > upper_limit:
                        direction = "High Outlier"
                    elif mark < lower_limit:
                        direction = "Low Outlier"
                    else:
                        direction = "Normal"

                    students.append({
                        "name": student.get("name", "Unknown"),
                        "percentage": mark,
                        "category": direction
                    })

                students.sort(key=lambda x: x["percentage"])


                # ==========================================
                # GROUP STUDENTS INTO PERCENTAGE RANGES
                # KEEP IQR CATEGORY FOR DOT COLOURS
                # ==========================================

                percentage_ranges = [
                    (91, 101, "91–100%"),
                    (81, 91, "81–90%"),
                    (71, 81, "71–80%"),
                    (61, 71, "61–70%"),
                    (51, 61, "51–60%"),
                    (41, 51, "41–50%"),
                    (31, 41, "31–40%"),
                    (21, 31, "21–30%"),
                    (11, 21, "11–20%"),
                    (0, 11, "0–10%"),
                ]

                range_students = {
                    label: []
                    for _, _, label in percentage_ranges
                }

                for student in students:

                    mark = student["percentage"]

                    for lower, upper, label in percentage_ranges:

                        if lower <= mark < upper:

                            range_students[label].append(student)
                            break

                bands = []
                for _, _, label in percentage_ranges:
                    band_students = range_students[label]
                    if band_students:
                        bands.append({
                            "range": label,
                            "range_average": round(
                                sum(student["percentage"] for student in band_students)
                                / len(band_students),
                                2,
                            ),
                            "students": band_students,
                        })

                division_data.append({"division": division, "bands": bands})

            subject_strip_data[subject] = division_data


        selected_strip_subject = (
            request.GET.get("box_subject", "").strip()
        )

        if selected_strip_subject not in subjects:
            selected_strip_subject = subjects[0] if subjects else ""



        charts.append(
            chart(
                "c1",
                "Subject Performance Across Divisions",
                (
                    "Compare average student performance "
                    "across divisions."
                    + (f", {F.stype}" if F.stype else "")
                ),
                bar(
                    subjects,
                    [
                        (
                            f"Division {d}",
                            [avgs.get((s, d)) for s in subjects]
                        )
                        for d in divs
                    ]
                ),
                tall=True
            )
        )


        # ==========================================
        # HIGHEST AND LOWEST SUBJECT BY DIVISION
        # ==========================================

        for d in divs:

            have = {
                s: avgs[(s, d)]
                for s in subjects
                if (s, d) in avgs
            }

            if have:

                hi = max(have, key=have.get)
                lo = min(have, key=have.get)

                table_hl.append({
                    "d": d,
                    "high": hi,
                    "high_avg": have[hi],
                    "low": lo,
                    "low_avg": have[lo]
                })


        # ==========================================
        # BEST AND WEAKEST DIVISION BY SUBJECT
        # ==========================================

        for s in subjects:

            have = {
                d: avgs[(s, d)]
                for d in divs
                if (s, d) in avgs
            }

            if have:

                b = max(have, key=have.get)
                w = min(have, key=have.get)

                table_bw.append({
                    "subject": s,
                    "best": b,
                    "best_avg": have[b],
                    "weak": w,
                    "weak_avg": have[w],
                    "gap": round(have[b] - have[w], 1),
                    "single": len(have) == 1
                })


        # ==========================================
        # OVERALL SUBJECT AVERAGES
        # ==========================================

        sub_all = {
            s: ds.avg([
                x
                for (ss, _), v in sd.items()
                if ss == s
                for x in v
            ])
            for s in subjects
        }

        top = max(sub_all, key=sub_all.get)
        low = min(sub_all, key=sub_all.get)


        # ==========================================
        # KPIs
        # ==========================================

        kpis = [
            kpi(
                "Total Subjects",
                len(subjects),
                F.stype or "No of subjects taught in class"
            ),

            kpi(
                "Best-Performing Subject across all divisions",
                top,
                f"Subject with the highest average marks {sub_all[top]}% average",
                "good"
            ),

            kpi(
                "Subject Needing Attention across all divisions",
                low,
                f"Subject with the lowest average marks {sub_all[low]}% average",
                "bad"
            ),

            kpi(
                "Divisions Analysed",
                len(divs),
                f"Number of divisions included in this comparison for Class {F.cls}"
            )
        ]


        # ==========================================
        # OVERALL PERFORMANCE IN EACH SUBJECT
        # ==========================================

        charts.append(
            chart(
                "c2",
                "Overall Performance in Each Subject",
                "See which subjects have higher and lower average marks across the class.",
                bar(
                    subjects,
                    [
                        (
                            "Class average",
                            [sub_all[s] for s in subjects]
                        )
                    ],
                    horizontal=True
                ),
                tall=True
            )
        )

    subject_5yr_points, subject_5yr_window = _build_5yr_subject_summary(
        D, F, school_id=ctx.get("school_id")
    )

    ctx.update(
        kpis=kpis,
        charts=charts,
        table_hl=table_hl,
        table_bw=table_bw,
        subject_strip_data=subject_strip_data if not ctx["empty"] else {},
        strip_subjects=subjects if not ctx["empty"] else [],
        selected_strip_subject=selected_strip_subject,
        selected_class=F.cls,
        subject_5yr_points=subject_5yr_points,
        subject_5yr_window=subject_5yr_window,
    )
    
    
    ctx["subject_history_source"] = recs
    ctx["subject_history_source"] = recs

    return finish(
        request,
        "Subject Strength",
        "principal/subject_strength.html",
        ctx,
        D,
        F
    )



# ---------------------------------------------------------------- Division Ranking
@login_required
def division_ranking(request):
    D, F, ctx = _base(request, require_class=True)

    if not F.cls and ctx["classes"]:
        F.cls = ctx["classes"][0]

    recs = [
        r for r in ds.records_for(D, F)
        if r["pct"] is not None
    ]

    ctx["empty"] = empty_reason(F, recs, D)

    rows, charts, kpis = [], [], []
    ai_summary_points = []
    ai_five_year_window = []

    if not ctx["empty"]:

        stu = {
            s["id"]: s
            for s in ds.students_in(D, F.cls)
        }

        overall = ds.student_overall(D, set(stu), recs)

        per = defaultdict(list)

        for sid, v in overall.items():
            per[stu[sid]["division"]].append(v)

        sub = defaultdict(lambda: defaultdict(list))

        for r in recs:
            sub[stu[r["student_id"]]["division"]][r["subject"]].append(r["pct"])

        # DIVISION-WISE CALCULATIONS
        for d, vals in per.items():
            average = ds.avg(vals)
            total_students = len(vals)
            high = sum(1 for v in vals if v >= HIGH)
            low = sum(1 for v in vals if v < PASS)
            middle = sum(1 for v in vals if PASS <= v < HIGH)

            rows.append({
                "d": d,
                "avg": average,
                "n": total_students,
                "high": high,
                "middle": middle,
                "low": low,
                "subjects": {
                    s: ds.avg(v)
                    for s, v in sub[d].items()
                }
            })

        # SORT DIVISIONS BY AVERAGE
        rows.sort(key=lambda r: -r["avg"])

        # ASSIGN RANK
        for i, r in enumerate(rows, 1):
            r["rank"] = i

        # SUBJECT COLUMNS
        subjects = sorted({
            s
            for r in rows
            for s in r["subjects"]
        })

        for r in rows:
            r["cells"] = [
                r["subjects"].get(s)
                for s in subjects
            ]

        ctx["subjects"] = subjects

        # CHART
        charts.append(
            chart(
                "c1",
                "Highest-Performing Divisions",
                f"Compare the average marks of each division to see which divisions are performing well and which may need improvement in Class {F.cls}",
                bar(
                    [f"Division {r['d']}" for r in rows],
                    [
                        (
                            "Average %",
                            [r["avg"] for r in rows]
                        )
                    ]
                )
            )
        )

        # KPIs
        kpis = [
            kpi(
                "Highest-Performing Division",
                rows[0]["d"],
                f"Division with the highest average marks {rows[0]['avg']}% Average",
                "good"
            ),
            kpi(
                "Students Scoring " + str(HIGH) + "% or above",
                sum(r["high"] for r in rows),
                "Number of students who scored at least 75%"
            ),
            kpi(
                f"Students Below {PASS}%",
                sum(r["low"] for r in rows),
                "Number of students who scored below 35%",
                "bad"
            ),
            kpi(
                "Students Included in Ranking",
                sum(r["n"] for r in rows),
                "Number of students considered for ranking"
            )
        ]

        # AI SUMMARIZER DATA (Same View, No Extra URL/Page)
        division_marks = [
            {
                "division": r["d"],
                "rank": r["rank"],
                "avg": r["avg"],
                "n": r["n"],
                "high": r["high"],
                "low": r["low"],
            }
            for r in rows
        ]

        school_id = (
            request.session.get("school_id")
            or AcademicYear.objects.filter(id=F.year)
            .values_list("school_id", flat=True)
            .first()
            or 1
        )

        ai_context = _collect_division_context(
            school_id=int(school_id),
            class_name=str(F.cls),
            selected_year_param=F.year,
            division_marks=division_marks,
            stream=str(getattr(F, "stream", "") or ""),
        )
        ai_five_year_window = ai_context["evaluated_5_year_window"]
        ai_summary_points = _generate_gemini_points(ai_context)

    if rows:
        total = sum(r["n"] for r in rows)
        ctx["ranking_evaluated"] = total
        kpis[3]["count_total"] = total
        for card in kpis[1:3]:
            card["count_total"] = total
            card["coverage"] = f"Of {total:,} students included in ranking"

    ctx.update(
        rows=rows,
        charts=charts,
        kpis=kpis,
        ai_summary_points=ai_summary_points,
        ai_five_year_window=ai_five_year_window,
    )
    ctx["division_history_source"] = recs

    return finish(
        request,
        "Division Ranking",
        "principal/division_ranking.html",
        ctx,
        D,
        F
    )


# ---------------------------------------------------------------- Examination Analysis
@login_required
def examination_analysis(request):
    D, F, ctx = _base(request, require_class=True)
    if not F.cls and ctx["classes"]:
        F.cls = ctx["classes"][0]
    base = ds.Filters({**request.GET.dict(), "exam": ""}, F.year, ctx["years"])
    base.cls, base.div, base.student = F.cls, F.div, F.student
    all_recs = [r for r in ds.records_for(D, base) if r["pct"] is not None]
    recs = [r for r in all_recs if not F.exam or r["exam_id"] == F.exam]
    ctx["empty"] = empty_reason(F, recs, D)
    rows, charts, kpis = [], [], []
    if not ctx["empty"]:
        by_exam = defaultdict(list)
        for r in all_recs:
            by_exam[r["exam_id"]].append(r["pct"])
        ex = [e for e in ctx["exam_list"] if e["id"] in by_exam]
        charts.append(chart("c1", "Overall Marks in Each Examination", f"Track how the class's average marks change from one examination to another in Class {F.cls}", line([e["name"] for e in ex], [("Average %", [ds.avg(by_exam[e["id"]]) for e in ex])])))
        divs = sorted({D["students"][r["student_id"]]["division"] for r in all_recs})
        dv = defaultdict(lambda: defaultdict(list))
        for r in all_recs:
            dv[D["students"][r["student_id"]]["division"]][r["exam_id"]].append(r["pct"])
        charts.append(chart("c2", "Trend Across Divisions", "Compare the average marks of each division across examinations to see how their performance changes.", line([e["name"] for e in ex], [(f"Division {d}", [ds.avg(dv[d].get(e["id"], [])) for e in ex]) for d in divs])))
        for e in ex:
            vals = by_exam[e["id"]]
            passing_marks = sum(v >= PASS for v in vals)
            rows.append({"exam": e["name"], "n": len(vals), "avg": ds.avg(vals),
                         "passing_marks": passing_marks, "pass": round(passing_marks * 100 / len(vals), 1),
                         "high": max(vals), "low": min(vals)})
        best = max(rows, key=lambda r: r["avg"])
        ctx["exam_note_context"] = (all_recs, [exam["id"] for exam in ex])
        kpis = [kpi("Total Examinations", len(rows), "Number of examinations conducted during the selected academic year"), kpi("Best-Performing Examination", best["exam"], f"Examination with the highest average marks {best['avg']}% Average", "good"),
                kpi("Overall Average Marks", f"{rows[-1]['avg']}%", f"Average marks scored across the examinations till {rows[-1]["exam"]}"), kpi("Student Pass Percentage", f"{rows[-1]['pass']}%", f"Percentage of students who scored {PASS}% or above")]
        latest = rows[-1]
        kpis[-1]["coverage"] = (
            f'{latest["passing_marks"]} ({latest["pass"]}%) of {latest["n"]:,} marks counted'
        )
    ctx.update(rows=rows, charts=charts, kpis=kpis)
    return finish(request, "Examination Analysis", "principal/examination_analysis.html", ctx, D, F)


# ---------------------------------------------------------------- Remedial Support (derived from marks)

@login_required
def remedial_support(request):
    D, F, ctx = _base(request, require_class=True)

    rows, kpis, charts = [], [], []

    # Require a class selection for class-wise analysis.
    if not F.cls:
        ctx["empty"] = "Please select a class to view remedial support."
    else:
        # Get records belonging only to the selected class.
        def class_records(data):
            return [
                r for r in data["records"]
                if r["pct"] is not None
                and str(
                    data["students"].get(r["student_id"], {}).get("class", "")
                ) == str(F.cls)
            ]

        recs = class_records(D)
        ctx["empty"] = empty_reason(F, recs, D)

        # Build remedial rows for any academic year.
        def build_remedial_rows(data, records):
            exam_order = {
                exam_id: index
                for index, exam_id in enumerate(
                    sorted(
                        data["exams"],
                        key=lambda eid: str(
                            data["exams"][eid].get("start") or ""
                        )
                    )
                )
            }

            grouped = defaultdict(list)

            for r in records:
                grouped[(r["student_id"], r["subject"])].append(r)

            result = []

            for (sid, subject), items in grouped.items():

                items.sort(
                    key=lambda r: exam_order.get(r["exam_id"], 0)
                )

                average = ds.avg([r["pct"] for r in items])

                if average < PASS:
                    student = data["students"].get(sid)

                    if not student:
                        continue

                    latest = items[-1]["pct"]

                    result.append({
                        "student_id": sid,
                        "student": student["name"],
                        "cls": student["class"],
                        "div": student["division"],
                        "subject": subject,
                        "avg": average,
                        "latest": latest,
                        "status": (
                            "Completed" if latest >= PASS else "Pending"
                        )
                    })

            result.sort(
                key=lambda r: (
                    r["status"] == "Completed",
                    r["avg"]
                )
            )

            return result

        if not ctx["empty"]:

            # Current academic year remedial data.
            rows = build_remedial_rows(D, recs)

            # --------------------------------
            # KPI 1: Students needing support
            # --------------------------------
            support_students = {
                r["student_id"] for r in rows
            }

            students_needing_support = len(support_students)

            # --------------------------------
            # Each remedial rate uses unique evaluated students in the same scope.
            evaluated_by_division = defaultdict(set)
            evaluated_by_subject = defaultdict(set)
            for record in recs:
                sid = record["student_id"]
                division = D["students"][sid]["division"] or "Unassigned"
                evaluated_by_division[division].add(sid)
                evaluated_by_subject[record["subject"]].add(sid)

            # KPI 2: Division needing most support
            # --------------------------------
            division_students = defaultdict(set)

            for r in rows:
                division = r["div"] or "Unassigned"
                division_students[division].add(r["student_id"])

            if division_students:

                max_support = max(
                    len(students)
                    for students in division_students.values()
                )

                top_divisions = [
                    division
                    for division, students in division_students.items()
                    if len(students) == max_support
                ]

                division_value = " / ".join(
                    f"Division {d}" for d in top_divisions
                )

                denominators = {len(evaluated_by_division[division]) for division in top_divisions}
                if len(denominators) == 1:
                    support_count = count_with_share(max_support, next(iter(denominators)))
                else:
                    support_count = ", ".join(
                        f"Division {division} {count_with_share(max_support, len(evaluated_by_division[division]))}"
                        for division in top_divisions
                    )
                division_sub = (
                    f"{support_count} students needing support "
                    f"in Class {F.cls}"
                )

            else:
                division_value = None
                division_sub = "No students below pass in this class"

            # --------------------------------
            # KPI 3: Subject Requiring Most Attention
            # --------------------------------

            # Count unique students requiring support in each subject.
            subject_students = defaultdict(set)

            for r in rows:
                subject_students[r["subject"]].add(r["student_id"])

            if subject_students:

                max_subject_students = max(
                    len(students)
                    for students in subject_students.values()
                )

                # Handle ties if multiple subjects have the same number
                # of students requiring support.
                top_subjects = [
                    subject
                    for subject, students in subject_students.items()
                    if len(students) == max_subject_students
                ]

                subject_value = " / ".join(top_subjects)

                denominators = {len(evaluated_by_subject[subject]) for subject in top_subjects}
                if len(denominators) == 1:
                    support_count = count_with_share(max_subject_students, next(iter(denominators)))
                else:
                    support_count = ", ".join(
                        f"{subject} {count_with_share(max_subject_students, len(evaluated_by_subject[subject]))}"
                        for subject in top_subjects
                    )
                subject_sub = (
                    f"{support_count} students requiring support "
                    f"in Class {F.cls}"
                )

            else:
                subject_value = "—"
                subject_sub = "No students below the pass mark in this class"


            # --------------------------------
            # Final three KPIs
            # --------------------------------

            kpis = [
                kpi(
                    "Students Requiring Support",
                    students_needing_support,
                    f"Class {F.cls} · Students with subject average below {PASS}%",
                    "bad"
                ),

                kpi(
                    "Division Requiring Most Support",
                    division_value,
                    division_sub,
                    "bad"
                ),

                kpi(
                    "Subject Requiring Most Attention",
                    subject_value,
                    subject_sub,
                    "bad"
                )
            ]
            # --------------------------------
            # Existing chart
            # --------------------------------

            cnt = defaultdict(int)

            for r in rows:
                cnt[r["subject"]] += 1

            top = sorted(
                cnt,
                key=cnt.get,
                reverse=True
            )[:8]

            if top:
                charts.append(
                    chart(
                        "c1",
                        "Subjects Where Students Need the Most Support",
                        "Shows the number of students scoring below the pass mark in each subject, helping identify subjects that need additional attention.",
                        bar(
                            top,
                            [("Cases", [cnt[s] for s in top])],
                            y_max=max(cnt.values()) + 1,
                            y_title="Count"
                        )
                    )
                )
                charts[-1]["countTotals"] = [[len(evaluated_by_subject[subject]) for subject in top]]

    if kpis:
        evaluated = len({r["student_id"] for r in recs})
        if evaluated:
            kpis[0]["count_total"] = evaluated
            kpis[0]["coverage"] = f"Of {evaluated:,} students with marks"
        ctx["remedial_history_source"] = (recs, evaluated, students_needing_support, build_remedial_rows)
        ctx["remedial_history_source"] = (recs, evaluated, students_needing_support, build_remedial_rows)
    
    remedial_ai_points, remedial_ai_window = (
        _build_remedial_ai_summary(
            D,
            F,
            rows,
            build_remedial_rows,
            school_id=getattr(request.principal, "school_id", None),
        )
        if F.cls
        else ([], "Past Academic Years")
    )

    ctx.update(
        rows=rows[:200],
        total_rows=len(rows),
        kpis=kpis,
        charts=charts,
        selected_class=F.cls,
        remedial_ai_points=remedial_ai_points,
        remedial_ai_window=remedial_ai_window,
    )

    return finish(
        request,
        "Remedial Support",
        "principal/remedial_support.html",
        ctx,
        D,
        F
    )



# ---------------------------------------------------------------- Student Achievements

@login_required
def student_achievements(request):
    D, F, ctx = _base(request, require_class=True)

    ids = {
        student["id"]
        for student in ds.students_in(D, cls=F.cls, div=F.div, stream=F.stream)
    }
    if F.student:
        ids &= {F.student}

    all_items = [
        {**achievement, "type": achievement.get("recorded_type", achievement["type"])}
        for achievement in D["achievements"]
        if achievement["student_id"] in ids
    ]

    # Available achievement categories
    achievement_categories = sorted(
        {
            str(a.get("type") or "").strip()
            for a in all_items
            if str(a.get("type") or "").strip()
        },
        key=str.casefold
    )

    # Selected category from dropdown
    selected_category = request.GET.get(
        "achievement_category", ""
    ).strip()

    if selected_category not in achievement_categories:
        selected_category = ""

    # Filter achievements by selected category
    items = [
        a for a in all_items
        if (
            not selected_category
            or str(a.get("type") or "").strip() == selected_category
        )
    ]

    ctx["achievement_categories"] = achievement_categories
    ctx["selected_achievement_category"] = selected_category

    ctx["empty"] = (
        "No achievements recorded for this selection."
        if not items else ""
    )

    achieving_students = {item["student_id"] for item in items}
    achievement_records = len(items)
    total_kpi = achievement_kpi(
        "Total Student Achievements",
        achievement_records, len(achieving_students), len(ids), class_name=F.cls,
    )
    kpis, charts, rows = ([total_kpi] if ids else []), [], []

    if items:
        students_by_category = defaultdict(set)
        by_div = defaultdict(int)

        for a in items:
            # Count achievement categories
            category = str(a.get("type") or "").strip()

            if category:
                students_by_category[category].add(a["student_id"])

            # Count achievements division-wise
            student = D["students"].get(a["student_id"])

            if student:
                division = str(
                    student.get("division") or ""
                ).strip() or "Unassigned"

                by_div[division] += 1

        # --------------------------------
        # KPI 2: Division with most achievements
        # --------------------------------
        if by_div:
            max_count = max(by_div.values())

            top_divisions = sorted(
                [
                    division
                    for division, count in by_div.items()
                    if count == max_count
                ]
            )

            division_value = " / ".join(
                f"Division {d}" if d != "Unassigned" else d
                for d in top_divisions
            )

            division_sub = (
                f"{count_with_share(max_count, achievement_records)} achievement records · Class {F.cls}"
            )
        else:
            division_value = "—"
            division_sub = "No division data available"

        # --------------------------------
        # KPI 3: Achievement categories
        # --------------------------------
        category_names = sorted(
            students_by_category,
            key=str.casefold
        )

        category_kpi = kpi(
            "Types of Achievements",
            len(category_names),
            "Number of different achievement categories recorded"
        )

        # Extra information for the category bullet list
        category_kpi["show_categories"] = True
        category_kpi["categories"] = category_names

        # --------------------------------
        # Final three KPIs
        # --------------------------------
        kpis = [
            total_kpi,

            kpi(
                "Divisions with Most Achievements",
                division_value,
                f"Divisions with the highest number of recorded achievements: {division_sub}"
            ),

            category_kpi
        ]

        # --------------------------------
        # Charts
        # --------------------------------
        if students_by_category:
            charts.append(
                chart(
                    "c1",
                    "Student Achievements by Category",
                    "Shows students with achievements in each category as a share of eligible students. A student can appear in more than one category.",
                    donut(
                        list(students_by_category),
                        [len(students) for students in students_by_category.values()],
                        PALETTE[:len(students_by_category)] * 3
                    )
                )
            )
            charts[-1]["countTotals"] = [[len(ids)] * len(students_by_category)]

        if by_div:
            labels = sorted(
                by_div,
                key=lambda d: d
            )

            charts.append(
                chart(
                    "c2",
                    "Achievements Across Divisions",
                    "Compare the number of recorded achievements in each division of the selected class.",
                    bar(
                        labels,
                        [
                            (
                                "Achievements",
                                [by_div[d] for d in labels]
                            )
                        ],
                        y_max=max(by_div.values()) + 1,
                        y_title="Count"
                    )
                )
            )
            charts[-1]["countTotals"] = [[achievement_records] * len(labels)]
            charts[-1]["countTooltip"] = {"title": "Division", "value": "Achievements"}

        # --------------------------------
        # Achievement table
        # --------------------------------
        for a in sorted(
            items,
            key=lambda a: (
                a["date"] or __import__("datetime").date.min
            ),
            reverse=True
        )[:50]:

            s = D["students"][a["student_id"]]

            rows.append({
                "student_id": a["student_id"],
                "student": s["name"],
                "cls": s["class"],
                "div": s["division"],
                "title": a["title"],
                "type": a["type"],
                "level": a.get("level") or "—",
                "date": a["date"]
            })

    ctx.update(
        kpis=kpis,
        charts=charts,
        rows=rows
    )
    ctx["achievement_history_source"] = (ids, items)

    return finish(
        request,
        "Student Achievements",
        "principal/student_achievements.html",
        ctx,
        D,
        F
    )

# ---------------------------------------------------------------- Student Analysis

@login_required
def student_analysis(request):
    D, F, ctx = _base(request, school_analysis=True)
    ctx["student"] = None

    if F.student:
        s = D["students"][F.student]

        recs = [
            r for r in D["records"]
            if r["student_id"] == F.student and r["pct"] is not None
        ]

        parent = Parent.objects.filter(id=s["parent_id"]).first()

        subs = defaultdict(list)
        for r in recs:
            subs[r["subject"]].append(r["pct"])

        att = D["att_by_student"].get(F.student, {})
        months, vals = ds.attendance_series(att) if att else ([], [])

        charts = []

        if subs:
            charts.append(
                chart(
                    "c1",
                    "Subject averages",
                    "All examinations this year",
                    bar(
                        list(subs),
                        [("Average %", [ds.avg(v) for v in subs.values()])],
                        horizontal=True
                    )
                )
            )

        if vals:
            charts.append(
                chart(
                    "c2",
                    "Monthly attendance",
                    "Present ÷ working days",
                    line(
                        [m.title() for m in months],
                        [("Attendance %", vals)],
                        "Attendance %"
                    )
                )
            )

        # Retrieve the actual Student model object
        school = request.principal.school

        student_obj = Student.objects.filter(
            id=F.student,
            school_id=request.principal.school_id
        ).first()

        # Default values
        library_data = {
            "is_reader": False,
            "total_books": 0,
            "active_books": 0,
            "favorite_type": None,
            "recent_books": [],
            "suggestion": "Encourage regular reading and library participation to support learning beyond the classroom."
        }

        project_data = {
            "has_projects": False,
            "project_count": 0,
            "projects": []
        }

        card_achievements = []

        growth = {}

        remedial_data = {
            "is_remedial": False,
            "session_count": 0,
            "subjects": [],
            "primary_remedial_subject": None,
            "primary_remedial_sessions": 0,
            "latest_note": "",
        }

        # Load real database data
        if student_obj:
            library_data = get_library_data(student_obj, school)

            project_data = get_project_data(student_obj, school)

            card_achievements = get_parent_achievements(
                student_obj,
                school
            )

            # Get the student's enrollment for the selected academic year
            enrollment = get_enrollment(
                student_obj,
                F.year,
                school
            )

            # Retrieve actual remedial session information
            remedial_data = get_remedial_data(enrollment)

            # Retrieve subject performance across academic years
            growth = get_subject_growth_journey(
                student_obj,
                F.year
            )

        # Current-year subject performance
        subject_averages = [
            {
                "name": subject,
                "percentage": ds.avg(scores)
            }
            for subject, scores in subs.items()
        ]



        subject_averages.sort(
            key=lambda item: item["percentage"],
            reverse=True
        )

        # ==========================================
        # SUBJECTS BELOW PASS PERCENTAGE
        # ==========================================

        PASS_PERCENTAGE = 35

        below_pass_subjects = [
            item["name"]
            for item in subject_averages
            if item["percentage"] is not None
            and item["percentage"] < PASS_PERCENTAGE
        ]

        # Number of subjects requiring remedial support
        remedial_sessions = len(below_pass_subjects)

        # KPI subtitle
        remedial_sub = (
            "Subjects below 35% require support"
            if below_pass_subjects
            else "No remedial support required"
        )

        top_subject = subject_averages[0] if subject_averages else None
        weak_subject = subject_averages[-1] if subject_averages else None


        # ==========================================
        # STUDENT DASHBOARD CHARTS
        # ==========================================

        # Calculate overall score
        overall_score_for_chart = ds.avg(
            [r["pct"] for r in recs]
        )
        # Flags used by the HTML template
        chart_overview_available = overall_score_for_chart is not None
        chart_subject_available = bool(subject_averages)

        # 1. OVERVIEW - DOUGHNUT CHART

        if overall_score_for_chart is not None:

            overview_cfg = donut(
                ["Overall Score", "Remaining"],
                [
                    overall_score_for_chart,
                    max(0, 100 - overall_score_for_chart)
                ],
                ["#2878ed", "#e8edf6"]
            )

            overview_cfg["options"].update({
                "cutout": "74%",
                "plugins": {
                    "legend": {"display": False},
                    "tooltip": {"enabled": False}
                }
            })

            charts.append(
                chart(
                    "student-overview-chart",
                    "Overview",
                    "Overall score",
                    overview_cfg
                )
            )

        # 2. SUBJECT PERFORMANCE - VERTICAL BAR CHART

        if subject_averages:

            subject_cfg = bar(
                [item["name"] for item in subject_averages],
                [
                    (
                        "Average %",
                        [
                            item["percentage"]
                            for item in subject_averages
                        ]
                    )
                ],
                horizontal=False
            )

            subject_cfg["data"]["datasets"][0].update({
                "backgroundColor": "#4e91f5",
                "borderRadius": 7,
                "maxBarThickness": 28
            })

            subject_cfg["options"]["plugins"] = {
                "legend": {"display": False}
            }

            subject_cfg["options"]["scales"]["y"].update({
                "ticks": {"stepSize": 20},
                "grid": {"color": "#edf1f7"},
                "title": {"display": False}
            })

            subject_cfg["options"]["scales"]["x"].update({
                "grid": {"display": False}
            })

            charts.append(
                chart(
                    "student-subject-performance-chart",
                    "Subject Performance",
                    "Average percentage by subject",
                    subject_cfg
                )
            )


        # Scholastic Journey data
        growth_subjects = growth.get("subjects", [])

        top_growth = growth.get("top_improving_subject")
        biggest_decline = growth.get("top_declining_subject")

        # Count subjects with positive growth
        improved_count = sum(
                    1 for item in growth_subjects
                    if item.get("trend") in ("Strong Growth", "Improving")
                )

                # Find subjects below the 60% threshold that are not improving
        risk_candidates = [
                    item for item in growth_subjects
                    if item.get("current_score") is not None
                    and item["current_score"] < 60
                    and item.get("trend") not in ("Strong Growth", "Improving")
                ]

        risk_subject = (
                    min(risk_candidates, key=lambda item: item["current_score"])
                    if risk_candidates else None
                )

        # Prepare Key Insights
        scholastic_insights = []

        if top_growth and top_growth.get("five_year_growth", 0) > 0:
                    years_present = top_growth.get("years_present", 0)
                    years_text = (
                        f"over {years_present} year{'s' if years_present != 1 else ''}"
                        if years_present else ""
                    )

                    scholastic_insights.append({
                        "icon": "📈",
                        "tone": "success",
                        "title": (
                            f'{top_growth["subject"]} improved '
                            f'{top_growth["first_score"]}% → '
                            f'{top_growth["current_score"]}% {years_text}'
                        ),
                        "detail": (
                            f'Growth of +{top_growth["five_year_growth"]}% — '
                            "highest improvement across all subjects."
                        ),
                    })

        if biggest_decline:
                    years_present = biggest_decline.get("years_present", 0)
                    years_text = (
                        f"over {years_present} year{'s' if years_present != 1 else ''}"
                        if years_present else ""
                    )

                    scholastic_insights.append({
                        "icon": "📉",
                        "tone": "danger",
                        "title": (
                            f'{biggest_decline["subject"]} dropped '
                            f'{biggest_decline["first_score"]}% → '
                            f'{biggest_decline["current_score"]}% {years_text}'
                        ),
                        "detail": (
                            f'Decline of {biggest_decline["five_year_growth"]}% — '
                            "needs focused revision and teacher consultation."
                        ),
                    })

        if weak_subject:
                    scholastic_insights.append({
                        "icon": "⚠️",
                        "tone": "warning",
                        "title": (
                            f'{weak_subject["name"]} · Current score '
                            f'{weak_subject["percentage"]}%, needs attention'
                        ),
                        "detail": (
                            "Consistently the weakest performing subject — "
                            "consider extra practice or tutoring."
                        ),
                    })

        if top_subject:
                    scholastic_insights.append({
                        "icon": "🌟",
                        "tone": "primary",
                        "title": (
                            f'{top_subject["name"]} · Current score '
                            f'{top_subject["percentage"]}%, strongest subject'
                        ),
                        "detail": (
                            "Maintain momentum — this area can anchor "
                            "overall academic confidence."
                        ),
                    })

        if risk_subject and (
                    not weak_subject
                    or risk_subject["subject"] != weak_subject["name"]
                ):
                    scholastic_insights.append({
                        "icon": "🔴",
                        "tone": "danger",
                        "title": (
                            f'{risk_subject["subject"]} · '
                            f'{risk_subject["current_score"]}%, at-risk and not improving'
                        ),
                        "detail": (
                            "Below the 60% benchmark with no upward trend."
                        ),
                    })




        # ==========================================
        # AI SUMMARY
        # ==========================================

        overall_score = overall_score_for_chart

        attendance_for_summary = (
            round(
                sum(v[0] for v in att.values()) * 100
                / sum(v[1] for v in att.values()),
                1
            )
            if att and sum(v[1] for v in att.values())
            else None
        )

        student_name = s.get("name") or "The student"

        def summary_pct(value):
            return f"{float(value):.2f}".rstrip("0").rstrip(".")

        ai_summary_intro = (
            f"Based on {student_name}'s performance this year, "
            "here are the key insights."
        )

        ai_summary = []

        # 1. Overall academic performance
        if overall_score is not None:
            performance_level = (
                "strong" if overall_score >= 80
                else "steady" if overall_score >= 60
                else "developing"
            )

            ai_summary.append({
                "label": student_name,
                "text": (
                    f"is showing {performance_level} academic performance "
                    f"this year with an overall average of "
                    f"{summary_pct(overall_score)}%."
                )
            })

        # 2. Strongest subject
        if top_subject:
            ai_summary.append({
                "label": "Strongest subject",
                "text": (
                    f'{top_subject["name"]} at '
                    f'{summary_pct(top_subject["percentage"])}% — '
                    "excellent performance maintained this year."
                )
            })

        # 3. Subject needing attention
        if weak_subject and (
            not top_subject or weak_subject["name"] != top_subject["name"]
        ):
            score = weak_subject["percentage"]

            action = (
                "urgent attention and structured support are recommended."
                if score < 50
                else "additional practice sessions would make a noticeable difference."
                if score < 65
                else "some extra revision before exams could improve this further."
            )

            ai_summary.append({
                "label": "Area needing focus",
                "text": (
                    f'{weak_subject["name"]} at {summary_pct(score)}% — {action}'
                )
            })

        # 4. Long-term growth
        if top_growth and top_growth.get("five_year_growth", 0) > 0:
            ai_summary.append({
                "label": "Growth journey",
                "text": (
                    f'{top_growth["subject"]} has shown the strongest improvement, '
                    f'rising from {summary_pct(top_growth["first_score"])}% '
                    f'to {summary_pct(top_growth["current_score"])}% — '
                    f'a gain of +{summary_pct(top_growth["five_year_growth"])} '
                    "percentage points over the available academic years."
                )
            })

        # 5. Declining subject
        if biggest_decline:
            ai_summary.append({
                "label": "Watch closely",
                "text": (
                    f'{biggest_decline["subject"]} has slipped from '
                    f'{summary_pct(biggest_decline["first_score"])}% '
                    f'to {summary_pct(biggest_decline["current_score"])}% '
                    "over the available academic years. "
                    "A conversation with the subject teacher may help prevent further decline."
                )
            })

        # 6. Overall growth picture
        if growth_subjects:
            improved_total = growth.get("improved_subject_count", improved_count)
            declining_total = growth.get("declining_subject_count", 0)

            growth_text = (
                f"{improved_total} of {len(growth_subjects)} subjects "
                "are on an upward trend"
            )

            if declining_total:
                growth_text += f", while {declining_total} need attention"

            ai_summary.append({
                "label": "Overall growth picture",
                "text": growth_text + "."
            })

        # 7. Attendance
        if attendance_for_summary is not None:
            ai_summary.append({
                "label": "Attendance",
                "text": (
                    f"The recorded attendance for this academic year is "
                    f"{summary_pct(attendance_for_summary)}%."
                )
            })

        # 8. Reading behaviour
        if library_data.get("is_reader"):
            books = library_data.get("total_books", 0)
            active = library_data.get("active_books", 0)
            genre = library_data.get("favorite_type")

            reading_text = f"{books} book(s) issued from the school library"

            if genre:
                reading_text += f", with {genre} as the most common book category"

            if active:
                reading_text += f" and {active} currently on loan"

            ai_summary.append({
                "label": "Reading behaviour",
                "text": reading_text + "."
            })
        else:
            ai_summary.append({
                "label": "Reading behaviour",
                "text": (
                    "No library activity has been recorded yet. "
                    "Encouraging regular reading can support comprehension "
                    "and vocabulary across subjects."
                )
            })

        # 9. Remedial support
        if remedial_data.get("is_remedial"):
            ai_summary.append({
                "label": "Remedial support",
                "text": (
                    f'{remedial_data.get("session_count", 0)} remedial sessions '
                    f'recorded'
                    + (
                        f' in {remedial_sub}'
                        if remedial_data.get("primary_remedial_subject")
                        else ""
                    )
                    + "."
                )
            })
        else:
            ai_summary.append({
                "label": "Remedial support",
                "text": (
                    "No remedial sessions are currently recorded "
                    "for the selected academic year."
                )
            })

        # 10. Projects and achievements
        project_count = project_data.get("project_count", 0)
        achievement_count = len(card_achievements)

        if project_count or achievement_count:
            participation_text = []

            if project_count:
                participation_text.append(
                    f"{project_count} project(s) completed"
                )

            if achievement_count:
                participation_text.append(
                    f"{achievement_count} achievement(s) recorded"
                )

            ai_summary.append({
                "label": "Projects & achievements",
                "text": (
                    f"{student_name} has "
                    + " and ".join(participation_text)
                    + " — showing engagement beyond regular academics."
                )
            })



        # Achievement and project participation areas
        participation_areas = {
                        a["category"]
                        for a in card_achievements
                        if a.get("category")
                    }

        participation_areas.update({
                        p["type"]
                        for p in project_data["projects"]
                        if p.get("type")
                    })

        participation_areas = sorted(participation_areas)

                    # Latest records
        latest_achievement = (
                        card_achievements[0]
                        if card_achievements else None
                    )

        latest_project = (
                        project_data["projects"][0]
                        if project_data["projects"] else None
                    )

                    # Existing Student Analysis data + new overview-card data
        ctx.update(
                        student=s,
                        overall=overall_score,
                        subjects=[
                            (k, ds.avg(v), len(v))
                            for k, v in sorted(subs.items())
                        ],
                        parent=parent,
                        charts=charts,

                        chart_overview_available=chart_overview_available,
                        chart_subject_available=chart_subject_available,

                        achievements=[
                            a for a in D["achievements"]
                            if a["student_id"] == F.student
                        ],

                        attendance_pct=attendance_for_summary,

                        # New three-card data
                        overview_top_subject=top_subject,
                        overview_weak_subject=weak_subject,

                        overview_improving_subject=(
                            growth.get("top_improving_subject")
                        ),

                        overview_declining_subject=(
                            growth.get("top_declining_subject")
                        ),

                        library_data=library_data,
                        project_data=project_data,
                        overview_achievements=card_achievements,
                        participation_areas=participation_areas,
                        latest_achievement=latest_achievement,
                        latest_project=latest_project,

                        # Scholastic Journey
                        scholastic_subjects=growth_subjects[:6],
                        scholastic_top_growth=(
                            top_growth
                            if top_growth and top_growth.get("five_year_growth", 0) > 0
                            else None
                        ),
                        scholastic_biggest_decline=biggest_decline,
                        scholastic_improved_count=improved_count,
                        scholastic_total_subjects=len(growth_subjects),
                        scholastic_remedial_sessions=remedial_sessions,
                        scholastic_evaluated_subjects=sum(
                            item["percentage"] is not None for item in subject_averages
                        ),
                        scholastic_remedial_sub=remedial_sub,
                        scholastic_remedial_subjects=below_pass_subjects,
                        scholastic_insights=scholastic_insights,
                        ai_summary_intro=ai_summary_intro,
                        ai_summary=ai_summary,
                    )

        ctx["empty"] = (
                        "" if recs
                        else "This student has no marks recorded for the selected year."
                    )

    else:
        ctx["empty"] = "Choose a class, division and student to see the profile."

    return finish(
                    request,
                    "Student Analysis",
                    "principal/student_analysis.html",
                    ctx,
                    D,
                    F
                )


def get_school_principal_name(user):

    if not user or not user.school_id:
        return ""

    principal = Teacher.objects.filter(
        school_id=user.school_id,
        designation__iexact="Principal"
    ).first()

    return principal.name if principal else ""

def get_context_data(self, **kwargs):
    context = super().get_context_data(**kwargs)
    print("=== CURRENT SESSION ===", dict(self.request.session))
    return context

from app.models import AcademicYear, Subject


def _build_5yr_subject_summary(D, F, school_id=None):
    """
    Aggregates the past academic years with marks (up to 5) for Class `F.cls`
    (respecting `F.stype` if selected) using cached `ds.load_year(..., marks_only=True)`
    datasets and the `Subject` -> `Teacher` model.
    """
    from collections import defaultdict
    from django.db.models import Q

    target_cls = str(F.cls or "").strip()
    if not target_cls:
        return [], "Past Academic Years"

    if not school_id and F.year:
        school_id = (
            AcademicYear.objects.filter(id=F.year)
            .values_list("school_id", flat=True)
            .first()
        )
    if not school_id:
        return [], "Past Academic Years"

    recent_years = list(
        AcademicYear.objects.filter(school_id=school_id)
        .order_by("-start_date")[:5]
    )
    recent_years.reverse()

    if not recent_years:
        return [], "Past Academic Years"

    year_ids = [y.id for y in recent_years]
    year_names = {y.id: y.name for y in recent_years}

    yr_subj_teachers = defaultdict(set)
    subj_qs = (
        Subject.objects.filter(
            Q(academic_year_id__in=year_ids)
            | Q(academic_year__isnull=True, division__academic_year_id__in=year_ids),
            school_id=school_id,
        )
        .select_related("class_ref", "division", "subject_master", "teacher")
    )
    for sub in subj_qs:
        if not sub.teacher or not sub.subject_master:
            continue
        y_id = sub.academic_year_id or (sub.division.academic_year_id if sub.division else None)
        if y_id not in year_names:
            continue
        norm = ds.normalize_class_and_stream(
            sub.class_ref.name if sub.class_ref else "",
            sub.division.name if sub.division else "",
        )
        if norm["grade"] != target_cls:
            continue
        if F.stype and (sub.subject_master.subject_type or "").strip() != F.stype:
            continue
        t_name = sub.teacher.name.strip()
        sec = norm["section"]
        label = f"{t_name} (Div {sec})" if sec else t_name
        yr_subj_teachers[(y_id, sub.subject_master.name)].add(label)

    yr_subj_marks = defaultdict(list)
    subj_all_marks = defaultdict(list)
    active_year_ids = []

    for y in recent_years:
        year_data = (
            D if str(y.id) == str(F.year)
            else ds.load_year(y.id, school_id=school_id, marks_only=True)
        )
        students_map = year_data.get("students") or {}
        class_sids = {
            sid for sid, st in students_map.items()
            if str(st.get("class", "")).strip() == target_cls
        }
        if not class_sids:
            continue

        year_had_marks = False
        for r in year_data.get("records") or []:
            if r.get("pct") is None or r.get("student_id") not in class_sids:
                continue
            if F.stype and str(r.get("type") or "").strip() != F.stype:
                continue
            subj_name = str(r.get("subject") or "").strip()
            if not subj_name:
                continue
            pct = float(r["pct"])
            yr_subj_marks[(y.id, subj_name)].append(pct)
            subj_all_marks[subj_name].append(pct)
            year_had_marks = True

        if year_had_marks:
            active_year_ids.append(y.id)

    if not active_year_ids or not subj_all_marks:
        return [], "Past Academic Years"

    yr_count = len(active_year_ids)
    window_label = (
        f"{year_names[active_year_ids[0]]} – {year_names[active_year_ids[-1]]}"
        if yr_count > 1
        else year_names[active_year_ids[0]]
    )

    def _fmt_teachers(y_id, subj_name):
        names = sorted(yr_subj_teachers.get((y_id, subj_name), []))
        return ", ".join(names)

    overall_avgs = {
        s: round(sum(vals) / len(vals), 1)
        for s, vals in subj_all_marks.items()
        if vals
    }
    yr_subj_avgs = {
        (y_id, s): round(sum(vals) / len(vals), 1)
        for (y_id, s), vals in yr_subj_marks.items()
        if vals
    }

    best_subj = max(overall_avgs, key=overall_avgs.get)
    worst_subj = min(overall_avgs, key=overall_avgs.get)

    

    all_subjects = sorted(overall_avgs.keys())
    growth_rows = []
    for s in all_subjects:
        s_years = [y_id for y_id in active_year_ids if (y_id, s) in yr_subj_avgs]
        if len(s_years) >= 2:
            y_start, y_end = s_years[0], s_years[-1]
            v_start, v_end = yr_subj_avgs[(y_start, s)], yr_subj_avgs[(y_end, s)]
            diff = round(v_end - v_start, 1)
            sign = "+" if diff > 0 else ""
            arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "▬")
            trend = "up" if diff > 0 else ("down" if diff < 0 else "flat")
            growth_rows.append({
                "subject": s,
                "range_text": f"{v_start}% → {v_end}%",
                "delta": f"{arrow} {sign}{diff}%",
                "trend": trend,
            })
        elif len(s_years) == 1:
            y_only = s_years[0]
            yr_short = f"'{str(year_names[y_only])[2:4]}"
            growth_rows.append({
                "subject": s,
                "range_text": f"{yr_subj_avgs[(y_only, s)]}% ({yr_short})",
                "delta": "—",
                "trend": "flat",
            })

    start_yr_short = f"'{str(year_names[active_year_ids[0]])[2:4]}"
    end_yr_short = f"'{str(year_names[active_year_ids[-1]])[2:4]}"
    range_col_label = (
        f"{start_yr_short} → {end_yr_short}"
        if len(active_year_ids) > 1
        else start_yr_short
    )

    points = [
        {
            "tag": f"Highest-Performing Subject ({window_label})",
            "tone": "good",
            "bullets": [
                f"<strong>{best_subj}</strong> led Class {target_cls} with a {yr_count}-year average of <strong>{overall_avgs[best_subj]}%</strong>.",
            ],
        },
        {
            "tag": f"Lowest-Performing Subject ({window_label})",
            "tone": "warn",
            "bullets": [
                f"<strong>{worst_subj}</strong> had the lowest {yr_count}-year average at <strong>{overall_avgs[worst_subj]}%</strong>.",
            ],
        },
        {
            "tag": f"{yr_count}-Year Growth Across All Subjects",
            "tone": "info",
            "growth_table": {
                "range_header": range_col_label,
                "rows": growth_rows,
            },
        },
    ]

    return points, window_label

def _build_remedial_ai_summary(D, F, current_rows, build_remedial_rows, school_id=None):
    """
    Dynamically evaluates up to the past 5 available academic years (up to F.year)
    for Class `F.cls`:
      1. Current batch remedial academic performance & subjects
      2. Previously under-remedial subjects & how they performed
      3. Year-by-year subject breakdown with assigned teachers (omitted if unassigned)
    """
    from collections import defaultdict
    from django.db.models import Q

    target_cls = str(F.cls or "").strip()
    if not target_cls:
        return [], "Past Academic Years"

    if not school_id and F.year:
        school_id = (
            AcademicYear.objects.filter(id=F.year)
            .values_list("school_id", flat=True)
            .first()
        )
    if not school_id:
        return [], "Past Academic Years"

    years_qs = AcademicYear.objects.filter(school_id=school_id).order_by("-start_date")
    if F.year and str(F.year).isdigit():
        sel_yr = years_qs.filter(id=int(F.year)).first()
        if sel_yr and sel_yr.start_date:
            years_qs = years_qs.filter(start_date__lte=sel_yr.start_date)

    candidate_years = list(years_qs)
    if not candidate_years:
        return [], "Past Academic Years"

    collected_years = []
    year_remedial_rows = {}

    for y in candidate_years:
        if len(collected_years) >= 5:
            break
        y_data = (
            D if str(y.id) == str(F.year)
            else ds.load_year(y.id, school_id=school_id, marks_only=True)
        )
        y_recs = [
            r for r in (y_data.get("records") or [])
            if r.get("pct") is not None
            and str((y_data.get("students") or {}).get(r["student_id"], {}).get("class", "")).strip() == target_cls
        ]
        if not y_recs:
            continue
        collected_years.append(y)
        year_remedial_rows[y.id] = (
            current_rows if str(y.id) == str(F.year)
            else build_remedial_rows(y_data, y_recs)
        )

    if not collected_years:
        return [], "Past Academic Years"

    collected_years.reverse()
    active_year_ids = [y.id for y in collected_years]
    year_names = {y.id: y.name for y in collected_years}
    yr_count = len(active_year_ids)
    window_label = (
        f"{year_names[active_year_ids[0]]} – {year_names[active_year_ids[-1]]}"
        if yr_count > 1
        else year_names[active_year_ids[0]]
    )


    current_yr_id = active_year_ids[-1]
    current_yr_name = year_names[current_yr_id]

    # 1. Current batch remedial performance
    cur_bullets = []
    if current_rows:
        cur_students = {r["student_id"] for r in current_rows}
        cur_avg = round(sum(r["avg"] for r in current_rows) / len(current_rows), 1)
        cur_latest = round(sum(r["latest"] for r in current_rows) / len(current_rows), 1)
        completed_n = sum(1 for r in current_rows if r["status"] == "Completed")
        pending_n = len(current_rows) - completed_n

        cur_bullets.append(
            f"In <strong>{current_yr_name}</strong>, <strong>{len(cur_students)}</strong> student(s) "
            f"across <strong>{len(current_rows)}</strong> subject case(s) are under remedial "
            f"(overall avg <strong>{cur_avg}%</strong>, latest exam avg <strong>{cur_latest}%</strong>; "
            f"<strong>{completed_n}</strong> cleared ≥{PASS}%, <strong>{pending_n}</strong> pending)."
        )

        by_sub_cur = defaultdict(list)
        for r in current_rows:
            by_sub_cur[r["subject"]].append(r)

        for s in sorted(by_sub_cur, key=lambda k: len(by_sub_cur[k]), reverse=True):
            items = by_sub_cur[s]
            s_avg = round(sum(x["avg"] for x in items) / len(items), 1)
            s_lat = round(sum(x["latest"] for x in items) / len(items), 1)
            cur_bullets.append(
                f"<strong>{s}:</strong> {len(items)} student{'s' if len(items) != 1 else ''}, "
                f"overall avg <strong>{s_avg}%</strong> → latest <strong>{s_lat}%</strong>"
            )
    else:
        cur_bullets.append(
            f"In <strong>{current_yr_name}</strong>, no students in Class {target_cls} have a subject average below {PASS}%."
        )

    # 2. Previous years' remedial subjects & outcomes
    prev_year_ids = active_year_ids[:-1]
    prev_bullets = []
    if prev_year_ids:
        prev_sub_cases = defaultdict(list)
        for y_id in prev_year_ids:
            for r in year_remedial_rows.get(y_id, []):
                prev_sub_cases[r["subject"]].append(r)

        if prev_sub_cases:
            all_prev_rows = [r for rows_list in prev_sub_cases.values() for r in rows_list]
            prev_avg = round(sum(r["avg"] for r in all_prev_rows) / len(all_prev_rows), 1)
            prev_lat = round(sum(r["latest"] for r in all_prev_rows) / len(all_prev_rows), 1)
            prev_cleared = sum(1 for r in all_prev_rows if r["status"] == "Completed")
            clear_rate = round(prev_cleared * 100 / len(all_prev_rows), 1)

            prev_bullets.append(
                f"Across the prior {len(prev_year_ids)} year(s), <strong>{len(all_prev_rows)}</strong> remedial case(s) "
                f"averaged <strong>{prev_avg}%</strong> overall and reached <strong>{prev_lat}%</strong> "
                f"in final exams (<strong>{clear_rate}%</strong> cleared ≥{PASS}%)."
            )

            for s, items in sorted(prev_sub_cases.items(), key=lambda kv: len(kv[1]), reverse=True):
                s_avg = round(sum(x["avg"] for x in items) / len(items), 1)
                s_lat = round(sum(x["latest"] for x in items) / len(items), 1)
                prev_bullets.append(
                    f"<strong>{s}:</strong> {len(items)} case{'s' if len(items) != 1 else ''}, "
                    f"avg <strong>{s_avg}%</strong> → latest <strong>{s_lat}%</strong>"
                )
        else:
            prev_bullets.append(
                f"No remedial cases were recorded in the prior {len(prev_year_ids)} academic year(s) for Class {target_cls}."
            )
    else:
        prev_bullets.append("No earlier academic year data is available before the selected year.")

    # 3. Year-by-year remedial subjects & assigned teachers
    yearly_bullets = []
    for y_id in active_year_ids:
        y_rows = year_remedial_rows.get(y_id, [])
        if not y_rows:
            yearly_bullets.append(f"<strong>{year_names[y_id]}:</strong> No remedial cases recorded.")
            continue

        by_sub = defaultdict(list)
        for r in y_rows:
            by_sub[r["subject"]].append(r)

        entries = []
        for s in sorted(by_sub, key=lambda k: len(by_sub[k]), reverse=True):
            items = by_sub[s]
            s_avg = round(sum(x["avg"] for x in items) / len(items), 1)
            entries.append(f"{s} ({len(items)} students, avg <strong>{s_avg}%</strong>)")
        yearly_bullets.append(f"<strong>{year_names[y_id]}:</strong> " + " · ".join(entries))

    points = [
        {
            "tag": f"Current Batch Remedial Performance ({current_yr_name})",
            "tone": "warn" if current_rows else "good",
            "bullets": cur_bullets,
        },
        {
            "tag": f"Previously Under Remedial ({yr_count}-Year Window)",
            "tone": "info",
            "bullets": prev_bullets,
        },
        {
            "tag": "Year-by-Year Remedial Subjects",
            "tone": "info",
            "bullets": yearly_bullets,
        },
    ]

    return points, window_label