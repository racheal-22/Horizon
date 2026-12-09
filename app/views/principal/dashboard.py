"""One function per page. Each reads validated filters, asks dataset.py for the data and returns a context.

Empty selections show an explanatory message instead of fake numbers: `empty` is the reason text.
"""

import statistics
from collections import defaultdict
from functools import wraps

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import render, redirect

from app.views.principal import integration
from app.views.principal import dataset as ds
from app.views.principal.context_processors import layout_context
from app.models import Parent, Student, User, Teacher, StudentAchievement
from statistics import pstdev

from app.views.parent.dashboard import (
    get_achievements as get_parent_achievements,
    get_enrollment,
    get_library_data,
    get_project_data,
    get_remedial_data,
    get_subject_growth_journey,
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
    ctx["chart_data"] = [c for c in ctx.get("charts", [])]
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

    # Count achievements for students in the selected group
    achievement_count = sum(
        1 for a in D["achievements"]
        if a["student_id"] in sids
    )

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
    att = defaultdict(lambda: [0, 0])
    for sid in sids:
        for m, (p, w) in D["att_by_student"].get(sid, {}).items():
            att[m][0] += p
            att[m][1] += w
    att_pct = round(sum(v[0] for v in att.values()) * 100 / sum(v[1] for v in att.values()), 1) if att and sum(v[1] for v in att.values()) else None
    ctx["empty"] = empty_reason(F, marked, D)
    ctx["kpis"] = [
    kpi("Total Students", len(stu), "Total number of students enrolled in the school"),

    kpi(
        "No. of Achievements across all categories",
        achievement_count,
        "Total number of recorded student achievements"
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


    # ==========================================
    # ACHIEVEMENTS COUNT BY CATEGORY
    # ==========================================

    achievement_counts = defaultdict(int)

    for achievement in D["achievements"]:
        if achievement["student_id"] in sids:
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
    return finish(request, "School Analysis", "principal/school_analysis.html", ctx, D, F)


def school_insights(overall):
    out = []
    if overall:
        below = sum(1 for v in overall.values() if v < PASS)
        high = sum(1 for v in overall.values() if v >= HIGH)
        if high or below:
            out.append(("High scorers", f"{high} of {len(overall)} students average {HIGH}% or more."))
        if below:
            out.append(("Below pass", f"{below} students average below {PASS}%."))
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


    ctx.update(
        kpis=kpis,
        charts=charts,
        table_hl=table_hl,
        table_bw=table_bw,
        subject_strip_data=subject_strip_data if not ctx["empty"] else {},
        strip_subjects=subjects if not ctx["empty"] else [],
        selected_strip_subject=selected_strip_subject
    )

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

            # Average marks
            average = ds.avg(vals)

            # Total students
            total_students = len(vals)

            # Students scoring 75% and above
            high = sum(
                1 for v in vals
                if v >= HIGH
            )

            # Students scoring below 35%
            low = sum(
                1 for v in vals
                if v < PASS
            )

            # Students scoring 35% to below 75%
            middle = sum(
                1 for v in vals
                if PASS <= v < HIGH
            )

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

    ctx.update(
        rows=rows,
        charts=charts,
        kpis=kpis
    )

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
            rows.append({"exam": e["name"], "n": len(vals), "avg": ds.avg(vals), "pass": round(sum(v >= PASS for v in vals) * 100 / len(vals), 1),
                         "high": max(vals), "low": min(vals)})
        best = max(rows, key=lambda r: r["avg"])
        kpis = [kpi("Total Examinations", len(rows), "Number of examinations conducted during the selected academic year"), kpi("Best-Performing Examination", best["exam"], f"Examination with the highest average marks {best['avg']}% Average", "good"),
                kpi("Overall Average Marks", f"{rows[-1]['avg']}%", f"Average marks scored across the examinations till {rows[-1]["exam"]}"), kpi("Student Pass Percentage", f"{rows[-1]['pass']}%", f"Percentage of students who scored {PASS}% or above")]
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

                division_sub = (
                    f"{max_support} students needing support "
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

                subject_sub = (
                    f"{max_subject_students} students requiring support "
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

    ctx.update(
        rows=rows[:200],
        total_rows=len(rows),
        kpis=kpis,
        charts=charts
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
    from app.models import StudentAchievement  # or import at top of file

    D, F, ctx = _base(request, require_class=True)

    ids = {
        s["id"]
        for s in ds.students_in(
            D,
            F.cls,
            F.div,
            F.stream
        )
    }

    if F.student:
        ids &= {F.student}

    school_id = (
        D.get("school_id")
        or (D["school"].id if D.get("school") else None)
        or User.objects.filter(id=request.session.get("user_id"))
        .values_list("school_id", flat=True)
        .first()
    )
    year_id = getattr(F, "year", None) or request.GET.get("year") or request.session.get("academic_year_id")

    qs = StudentAchievement.objects.filter(
        school_id=school_id,
        academic_year_id=year_id,
        student_id__in=ids,
    ).values(
        "id",
        "student_id",
        "title",
        "type",
        "description",
        "date",
    )

    all_items = [
        {
            "id": row["id"],
            "student_id": row["student_id"],
            "title": row["title"],
            "type": row["type"],
            "description": row["description"],
            "level": None,  # column not in public.student_achievement; renders as "—" below
            "date": row["date"],
        }
        for row in qs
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

    kpis, charts, rows = [], [], []

    if items:
        types = defaultdict(int)
        by_div = defaultdict(int)

        for a in items:
            # Count achievement categories
            category = str(a.get("type") or "").strip()

            if category:
                types[category] += 1

            # Count achievements division-wise
            student = D["students"].get(a["student_id"])

            if student:
                division = str(
                    student.get("division") or ""
                ).strip() or "Unassigned"

                by_div[division] += 1

        # --------------------------------
        # KPI 1: Class-wise achievements
        # --------------------------------
        class_achievements = len(items)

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
                f"{max_count} achievement records · Class {F.cls}"
            )
        else:
            division_value = "—"
            division_sub = "No division data available"

        # --------------------------------
        # KPI 3: Achievement categories
        # --------------------------------
        category_names = sorted(
            types.keys(),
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
            kpi(
                "Total Student Achievements",
                class_achievements,
                f"Number of achievement records in Class {F.cls}"
            ),

            kpi(
                "Divisions with Most Achievements",
                division_value,
                "Divisions with the highest number of recorded achievements"
            ),

            category_kpi
        ]

        # --------------------------------
        # Charts
        # --------------------------------
        if types:
            charts.append(
                chart(
                    "c1",
                    "Student Achievements by Category",
                    "Shows how achievements are distributed across Academic, Cultural, Sports and Technology categories.",
                    donut(
                        list(types),
                        list(types.values()),
                        PALETTE[:len(types)] * 3
                    )
                )
            )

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
                        [f"{F.cls}-{d}" for d in labels],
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
