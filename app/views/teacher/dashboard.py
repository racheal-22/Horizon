import re
from calendar import monthrange
from collections import defaultdict
from datetime import timedelta
from statistics import mean

from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.db.models.functions import TruncMonth
from django.db.models import Count, F, Q, Sum, Avg

from app.count_display import count_with_share
from app.models import Homework, Mark, Remedial, Subject, Teacher, TeacherAttendance, TeacherSubstitute, User
from app.historical_comparisons import History
from app.interpretation_placement import division_points, largest_change, recorded, recorded_counts
from app.views.principal import dataset as ds
from app.views.principal.dashboard import bar, by_subject_division, chart, donut


NAVIGATION = (

    ("analysis", "Overall Student Analysis", "student.png"),
    ("profile", "Teacher Profile", "overview.png"),

)



def teacher_logged_in_user(request):

    user_id = request.session.get("user_id")

    if not user_id:
        return None

    return User.objects.select_related("school").filter(
        id=user_id,
        role="T"
    ).first()


def teacher_dashboard(request):
    user = teacher_logged_in_user(request)
    if not user:
        return redirect("login")

    panel = request.GET.get("panel", "analysis")
    if panel not in {key for key, _, _ in NAVIGATION}:
        panel = "analysis"

    dashboard_url = reverse("teacher_dashboard")
    context = {
        "panel": panel,
        "navigation": [
            {
                "label": label,
                "icon": icon,
                "url": f"{dashboard_url}?panel={key}",
                "active": key == panel,
            }
            for key, label, icon in NAVIGATION
        ],
        "teacher": user,
    }
    if panel == "analysis":
        context.update(student_analysis_context(request.GET, user.school_id))
    elif panel == "profile":
        context.update(teacher_profile_context(
            request.GET, user, request.session.get("academic_year_id"),
        ))
    return render(request, "teacher/dashboard.html", context)


def teacher_profile_context(params, user, login_year):
    teacher = linked_teacher(user)
    return teacher_profile_for(params, teacher, login_year, assigned_only=True) if teacher else {}


def linked_teacher(user):
    teachers = Teacher.objects.filter(school_id=user.school_id, is_delete="N")
    if user.reg_id is not None:
        matches = teachers.filter(teacher_id=user.reg_id)
    else:
        matches = teachers.filter(email__iexact=user.email).exclude(email="")
    matches = list(matches[:2])
    return matches[0] if len(matches) == 1 else None


def school_subject_assignments(school_id):
    return Subject.objects.filter(
        Q(school_id=school_id) | Q(school__isnull=True),
        Q(subject_master__school_id=school_id) | Q(subject_master__school__isnull=True),
        Q(division__school_id=school_id) | Q(division__school__isnull=True),
        class_ref__school_id=school_id,
        academic_year__school_id=school_id,
    )


def profile_years(teacher, assignments):
    school_years, _ = ds.academic_years(teacher.school_id)

    teacher_year_ids = set(
        assignments.values_list("academic_year_id", flat=True)
    )
    teacher_year_ids.update(
        Homework.objects.filter(teacher=teacher).values_list("academic_year_id", flat=True)
    )
    teacher_year_ids.update(
        TeacherSubstitute.objects.filter(teacher=teacher).values_list("division__academic_year_id", flat=True)
    )
    teacher_year_ids.update(
        Remedial.objects.filter(teacher=teacher).values_list("division__academic_year_id", flat=True)
    )
    teacher_year_ids.update(
        teacher.received_remarks.values_list("academic_year_id", flat=True)
    )

    # Also include years where the teacher has attendance records within that year's date range
    attendance_dates = list(
        teacher.attendance_records.filter(
            Q(school_id=teacher.school_id) | Q(school__isnull=True)
        ).values_list("date", flat=True)
    )
    if attendance_dates:
        for yr in school_years:
            if any(yr.start_date <= d <= yr.end_date for d in attendance_dates):
                teacher_year_ids.add(yr.pk)

    teacher_year_ids.discard(None)

    teacher_years = sorted(
        [yr for yr in school_years if yr.pk in teacher_year_ids],
        key=lambda yr: (yr.start_date, yr.pk),
        reverse=True,
    )[:5]

    # Fallback if a newly onboarded teacher has no historical records yet
    if not teacher_years:
        teacher_years = sorted(
            school_years,
            key=lambda yr: (yr.start_date, yr.pk),
            reverse=True,
        )[:5]

    return {str(yr.pk): yr for yr in teacher_years}


def teacher_profile_for(params, teacher, login_year=None, *, selected_year=None, assigned_only=False):
    school_id = teacher.school_id
    assignments = school_subject_assignments(school_id).filter(teacher=teacher)
    if assigned_only:
        assignments = assignments.filter(
            division__academic_year_id=F("academic_year_id"), division__class_ref_id=F("class_ref_id"),
        )
    years = {str(selected_year.pk): selected_year} if selected_year else profile_years(teacher, assignments)
    default_year = next((key for key, yr in years.items() if yr.is_active), next(iter(years), ""))
    year = years.get(params.get("year")) or years.get(str(login_year)) or years.get(default_year)
    rows = list(assignments.filter(academic_year=year).select_related("class_ref", "subject_master")) if year else []
    classes = sorted(
        {row.class_ref_id: row.class_ref for row in rows}.values(),
        key=lambda cls: (ds.natural(cls.name), cls.stream or "", cls.pk),
    )
    selected_class = next(
        (cls for cls in classes if str(cls.pk) == params.get("performance_class")),
        classes[0] if classes else None,
    )
    class_rows = [row for row in rows if row.class_ref == selected_class]
    subjects = sorted(
        {row.subject_master_id: row.subject_master for row in class_rows}.values(),
        key=lambda subject: (subject.name.casefold(), subject.pk),
    )
    core_ids = {
        subject.pk for subject in subjects
        if matches_specialization(teacher.special_sub, subject)
    }
    selected_subject = next(
        (subject for subject in subjects if str(subject.pk) == params.get("performance_subject")),
        subjects[0] if subjects else None,
    )

    teacher_attendance = teacher.attendance_records.filter(
        Q(school_id=school_id) | Q(school__isnull=True),
    )
    attendance_qs = (
        teacher_attendance.filter(date__range=(year.start_date, year.end_date))
        if year else teacher_attendance.none()
    )
    school_days = TeacherAttendance.objects.filter(
        Q(school_id=school_id) | Q(school__isnull=True, teacher__school_id=school_id)
    )
    school_days = (
        school_days.filter(date__range=(year.start_date, year.end_date))
        if year else school_days.none()
    )

    latest_attendance = attendance_qs.order_by("-date", "-pk").first()
    attendance = None
    if latest_attendance:
        if latest_attendance.attendance_percentage and latest_attendance.attendance_percentage > 0:
            attendance = {
                "attendance_percentage": latest_attendance.attendance_percentage,
                "date": latest_attendance.date,
            }
        else:
            present_dates = set(
                attendance_qs.filter(is_present=True).values_list("date", flat=True)
            )
            total_working_days = school_days.values("date").distinct().count()

            pct = round((len(present_dates) / total_working_days) * 100, 2) if total_working_days else 0
            attendance = {
                "attendance_percentage": pct,
                "date": latest_attendance.date,
            }

    remarks = teacher.received_remarks.filter(
        Q(school_id=school_id) | Q(school__isnull=True),
        data_entry_by_id=1,
        remark_desc__isnull=False,
    ).exclude(remark_desc="")

    if year:
        remarks = remarks.filter(
            Q(academic_year=year)
            | Q(academic_year__isnull=True, remark_date__range=(year.start_date, year.end_date))
        )
    else:
        remarks = remarks.none()

    performance_charts = []
    if selected_subject:
        selected_assignments = [
            row for row in class_rows if row.subject_master_id == selected_subject.pk
        ]
        performance_charts = profile_performance_chart(
            year, selected_class, selected_subject, selected_assignments, selected_subject.pk in core_ids,
        )

    history = History(school_id, years.values(), year.id) if year else None
    activity = profile_activity(params, teacher, year, school_days, teacher_attendance, history=history)
    year_subjects = {row.subject_master_id: row.subject_master for row in rows}.values()
    profile_insight = profile_comparison_insight(performance_charts[0]) if performance_charts else None
    all_dropdown_years = (
        profile_years(teacher, assignments).values()
        if selected_year else years.values()
    )
    teacher_ai_points, teacher_ai_window = _build_teacher_profile_ai_summary(
        teacher, school_id, year, dropdown_years=all_dropdown_years
    )
    return {
        "teacher": teacher,
        "profile_teacher": teacher,
        "qualifications": ", ".join(
            value.strip() for value in (teacher.academic_qual, teacher.professional_qual)
            if value and value.strip()
        ),
        "attendance": attendance,
        "remarks": remarks.order_by("-academic_year__start_date", "-remark_date", "-pk"),
        "years": years.values(),
        "selected_year": year,
        "classes": classes,
        "selected_class": selected_class,
        "subjects": subjects,
        "selected_subject": selected_subject,
        "core_subjects": sorted({
            subject.name for subject in year_subjects if matches_specialization(teacher.special_sub, subject)
        }, key=str.casefold),
        "other_subjects": sorted({
            subject.name for subject in year_subjects if not matches_specialization(teacher.special_sub, subject)
        }, key=str.casefold),
        "performance_chart": next(iter(performance_charts), None),
        "profile_insight": profile_insight,
        **activity,
        "charts": activity["charts"] + performance_charts,
        "teacher_ai_points": teacher_ai_points,
        "teacher_ai_window": teacher_ai_window,
    }


def profile_activity(params, teacher, year, school_days, attendance, *, history=None):
    year_attendance = (
        attendance.filter(date__range=(year.start_date, year.end_date))
        if year else attendance.none()
    )

    latest_record = year_attendance.order_by("-date", "-pk").first()
    working_days = latest_record.total_working_days if latest_record else None
    present = latest_record.present_days if latest_record else None
    absent = latest_record.absent_days if latest_record else None
    attendance_count_total = (
        working_days if present is not None and absent is not None
        and present >= 0 and absent >= 0 and present + absent == working_days else None
    )

    charts = []
    if latest_record and (present is not None or absent is not None):
        cfg = donut(["Present", "Absent"], [present, absent], ["#0f766e", "#e49b81"])
        cfg["options"]["cutout"] = "76%"
        cfg["options"]["plugins"]["legend"]["display"] = False
        charts.append({**chart("profile-attendance", "Attendance", "", cfg), "useDatasetColors": True,
                       "countTotals": [[attendance_count_total] * 2]})

    teacher_homework = Homework.objects.filter(
        Q(school_id=teacher.school_id) | Q(school__isnull=True),
        teacher=teacher,
    )
    homework = teacher_homework.filter(academic_year=year) if year else Homework.objects.none()
    homework_classes = {
        str(pk): f"{name} ({stream})" if stream else name
        for pk, name, stream in homework.exclude(class_ref=None).values_list(
            "class_ref_id", "class_ref__name", "class_ref__stream"
        ).distinct()
    }
    homework_class = params.get("homework_class", "")
    homework_scope = Q()
    if homework_class in homework_classes:
        homework_scope &= Q(class_ref_id=homework_class)
        homework = homework.filter(homework_scope)
    else:
        homework_class = ""
    homework_subjects = {
        name for direct, linked in homework.values_list(
            "subject_master__name", "subject__subject_master__name"
        ).distinct()
        if (name := direct or linked)
    }
    homework_subject = params.get("homework_subject", "")
    if homework_subject in homework_subjects:
        subject_scope = (
            Q(subject_master__name=homework_subject)
            | Q(subject_master__isnull=True, subject__subject_master__name=homework_subject)
        )
        homework_scope &= subject_scope
        homework = homework.filter(subject_scope)
    else:
        homework_subject = ""
    counts = homework.aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status=Homework.Status.COMPLETED)),
        pending=Count("pk", filter=Q(status=Homework.Status.PENDING)),
    )
    attendance_note = teacher_attendance_history(history, attendance, latest_record) if history else None
    homework_note = None
    if history and counts["total"]:
        now_end, old_end = history.ends
        if homework.filter(start_date__date__range=(year.start_date, now_end)).count() == counts["total"]:
            earlier = teacher_homework.filter(academic_year=history.previous,
                start_date__date__range=(history.previous.start_date, old_end))
            if earlier.exists():
                homework_note = recorded_counts(
                    "teacher.profile.homework", "teacher_homework_assignment_count", "Homework given across academic years",
                    history.count_points(earlier.filter(homework_scope).count(), counts["total"]),
                    detail="Uses the same teacher, class and subject filters over equal elapsed periods.",
                    outcome="These are assignment totals. They do not measure completion or teaching quality.",
                )
    if counts["total"]:
        cfg = bar(["Homework given"], [
            ("Completed", [counts["completed"]]), ("Pending", [counts["pending"]]),
        ], stacked=True, horizontal=True, y_max=None, y_title="Assignments")
        cfg["options"]["scales"]["x"]["stacked"] = True
        cfg["options"]["plugins"]["legend"]["display"] = False
        for dataset, color in zip(cfg["data"]["datasets"], ("#2563a7", "#b5cbe4")):
            dataset["backgroundColor"] = color
            dataset["maxBarThickness"] = 48
        charts.append({**chart("profile-homework", "Homework status", "", cfg), "useDatasetColors": True,
                       "countTotals": [[counts["total"]], [counts["total"]]]})

    substitutions = list(TeacherSubstitute.objects.filter(
        school_id=teacher.school_id, teacher=teacher, division__academic_year=year,
        date__range=(year.start_date, year.end_date),
    ).select_related("class_ref", "division", "subject__subject_master").order_by("-date", "-pk")) if year else []
    substitution_classes = {
        str(row.division_id): division_label(row.class_ref, row.division)
        for row in substitutions
    }
    substitution_subjects = {row.subject.subject_master.name for row in substitutions}
    substitution_class = params.get("substitution_class", "")
    if substitution_class not in substitution_classes:
        substitution_class = ""
    substitution_subject = params.get("substitution_subject", "")
    if substitution_subject not in substitution_subjects:
        substitution_subject = ""

    remedials = Remedial.objects.filter(
        school_id=teacher.school_id, teacher=teacher, division__academic_year=year,
    ).select_related("class_ref", "division", "subject__subject_master") if year else Remedial.objects.none()
    groups = defaultdict(lambda: defaultdict(set))
    for row in remedials.iterator():
        groups[row.subject.subject_master.name][division_label(row.class_ref, row.division)].add(row.student_id)

    return {
        "charts": charts,
        "working_days": working_days,
        "attendance_count_total": attendance_count_total,
        "present_days": present,
        "absent_days": absent,
        "homework_counts": counts,
        "homework_note": homework_note,
        "teacher_attendance_note": attendance_note,
        "homework_classes": sorted(homework_classes.items(), key=lambda pair: ds.natural(pair[1])),
        "homework_class": homework_class,
        "homework_subjects": sorted(homework_subjects, key=str.casefold),
        "homework_subject": homework_subject,
        "has_substitutions": bool(substitutions),
        "substitution_classes": sorted(substitution_classes.items(), key=lambda pair: ds.natural(pair[1])),
        "substitution_class": substitution_class,
        "substitution_subjects": sorted(substitution_subjects, key=str.casefold),
        "substitution_subject": substitution_subject,
        "substitutions": [
            row for row in substitutions
            if (not substitution_class or str(row.division_id) == substitution_class)
            and (not substitution_subject or row.subject.subject_master.name == substitution_subject)
        ],
        "remedial_groups": [
            {
                "subject": subject,
                "total": len(set().union(*divisions.values())),
                "divisions": [(label, len(divisions[label])) for label in sorted(divisions, key=ds.natural)],
            }
            for subject, divisions in sorted(groups.items(), key=lambda item: item[0].casefold())
        ],
    }


def teacher_attendance_history(history, attendance, current):
    if not current or not history.current.start_date <= current.date <= history.ends[0]:
        return None
    previous_date = history.previous.start_date + (current.date - history.current.start_date)
    previous = attendance.filter(date=previous_date).order_by("-pk").first()
    rows = (previous, current)
    if any(not row or not row.total_working_days or row.present_days is None or row.absent_days is None
           or min(row.present_days, row.absent_days) < 0
           or row.present_days + row.absent_days != row.total_working_days for row in rows):
        return None
    return recorded(
        "teacher.profile.attendance", "teacher_recorded_attendance_rate", "Attendance at the same point in the academic year",
        history.count_points(*(100 * row.present_days / row.total_working_days for row in rows)),
        detail=" ".join(f"On {row.date:%d %b %Y}, {count_with_share(row.present_days, row.total_working_days)} of {row.total_working_days} working days were recorded as present."
                        for row in rows),
        outcome="This describes the same teacher’s recorded attendance.",
    )


def division_label(cls, division):
    stream = f" ({cls.stream})" if cls.stream else ""
    return f"{cls.name}{stream} · {division.name}"


def matches_specialization(specialization, subject):
    specialization = " ".join((specialization or "").casefold().split())
    name = " ".join(subject.name.casefold().split())
    if name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", specialization):
        return True
    return subject.source_sm_id is not None and specialization == str(subject.source_sm_id)


def profile_performance_chart(year, selected_class, subject, assignments, is_core):
    school_id = year.school_id
    taught_divisions = {
        assignment.division_id for assignment in assignments if assignment.division_id
    }
    assignment_ids = {assignment.pk for assignment in assignments}
    subject_filter = Q(exam_subject__subject__subject_master=subject)
    if subject.name and subject.name.strip():
        subject_filter |= Q(
            exam_subject__subject__subject_master__name__iexact=subject.name.strip(),
            exam_subject__subject__subject_master__subject_type=subject.subject_type,
        )

    marks = Mark.objects.filter(
        subject_filter,
        Q(school_id=school_id) | Q(school__isnull=True),
        Q(exam_subject__school_id=school_id) | Q(exam_subject__school__isnull=True),
        Q(exam_subject__subject__school_id=school_id) | Q(exam_subject__subject__school__isnull=True),
        Q(student_enrollment__division__school_id=school_id) | Q(student_enrollment__division__school__isnull=True),
        Q(student_enrollment__school_id=school_id) | Q(student_enrollment__school__isnull=True),
        exam_subject__exam__school_id=school_id,
        exam_subject__exam__academic_year=year,
        student_enrollment__academic_year=year,
        student_enrollment__division__class_ref=selected_class,
        exam_subject__subject__division_id=F("student_enrollment__division_id"),
    ).order_by("pk").values_list(
        "student_enrollment_id", "exam_subject_id", "exam_type_id",
        "student_enrollment__division_id", "student_enrollment__division__name",
        "percentage", "is_present", "exam_subject__exam_id", "exam_subject__exam__start_date",
    )

    # Use the import's key so separate marks headings for the same exam are retained.
    latest_marks = {}
    for enrollment_id, exam_subject_id, heading_id, division_id, name, percentage, is_present, exam_id, exam_date in marks.iterator():
        latest_marks[enrollment_id, exam_subject_id, heading_id] = (division_id, name, percentage, is_present, exam_id, exam_date)

    by_exam = defaultdict(lambda: defaultdict(list))
    division_names = {}
    for division_id, name, percentage, is_present, exam_id, exam_date in latest_marks.values():
        if percentage is not None and is_present == "Y":
            division_names[division_id] = name
            by_exam[exam_date, exam_id][division_id].append(percentage)
    if not by_exam:
        return []

    # Compare a single exam across as many divisions as the recorded marks allow.
    comparison_exam = max(by_exam, key=lambda exam: (len(by_exam[exam]), exam))
    percentages = by_exam[comparison_exam]
    divisions = sorted(percentages, key=lambda pk: (ds.natural(division_names[pk]), pk))

    # Enrollment points to the imported Division row. Use its class and division
    # to find teacher assignments for the same subject without locking Subject.academic_year.
    teacher_names = defaultdict(set)
    assignment_subject_filter = Q(subject_master=subject)
    if subject.name and subject.name.strip():
        assignment_subject_filter |= Q(
            subject_master__name__iexact=subject.name.strip(), subject_master__subject_type=subject.subject_type,
        )

    division_assignments = Subject.objects.filter(
        assignment_subject_filter,
        Q(school_id=school_id) | Q(school__isnull=True),
        class_ref=selected_class,
        division_id__in=divisions,
        teacher__school_id=school_id,
        teacher__is_delete="N",
    ).values_list("pk", "division_id", "teacher__name")
    for assignment_id, division_id, name in division_assignments:
        if name and (division_id not in taught_divisions or assignment_id in assignment_ids):
            teacher_names[division_id].add(name)

    labels = [
        [division_names[pk], *sorted(teacher_names[pk], key=str.casefold)]
        if teacher_names[pk] else division_names[pk]
        for pk in divisions
    ]
    averages = {pk: round(float(mean(percentages[pk])), 2) for pk in divisions}
    assignment = "Specialization" if is_core else "Outside specialization"
    return [chart(
        "teacher-profile-performance",
        f"{subject.name} Performance Across Divisions",
        f"{assignment}. Each bar shows the division's average exam percentage. Assigned teachers appear beneath the division name.",
        bar(labels, [
            ("Divisions you teach", [averages[pk] if pk in taught_divisions else None for pk in divisions]),
            ("Other divisions", [averages[pk] if pk not in taught_divisions else None for pk in divisions]),
        ], stacked=True),
        tall=True,
    )]


def profile_comparison_insight(card):
    data = card["cfg"]["data"]
    taught, other = (series["data"] for series in data["datasets"])

    def label(index):
        value = data["labels"][index]
        return f"Division {value[0] if isinstance(value, list) else value}"

    taught_values = [(value, index) for index, value in enumerate(taught) if value is not None]
    other_values = [(value, index) for index, value in enumerate(other) if value is not None]
    if not taught_values or not other_values:
        return None
    own, peer = max(
        ((min(taught_values), max(other_values)), (max(taught_values), min(other_values))),
        key=lambda pair: (abs(pair[0][0] - pair[1][0]), label(pair[0][1]), label(pair[1][1])),
    )
    return recorded(
        "teacher.profile.division_chart", "same_exam_subject_division_average", "Largest gap between taught and other divisions",
        [(label(peer[1]), peer[0]), (label(own[1]), own[0])],
        detail="These are the displayed averages with the largest gap for the same subject and examination.",
    )


def student_analysis_context(params, school_id):
    years, active_year = ds.academic_years(school_id)
    years = years[:5]
    year_ids = {str(option.id) for option in years}
    default_year = active_year if active_year in year_ids else str(years[0].id) if years else ""
    year = params.get("year", default_year)
    if year not in year_ids:
        year = default_year

    data = (
        ds.load_year(year, school_id, marks_only=True)
        if year else {"students": {}, "records": []}
    )
    classes = ds.class_names(data)
    default_class = next(iter(classes), "")
    selected_class = params.get("cls")
    if selected_class not in classes:
        selected_class = default_class

    class_students = ds.students_in(data, cls=selected_class) if selected_class else []
    streams_by_student = {}
    if selected_class in ("11", "12"):
        for student in class_students:
            # A class can list every stream offered across its divisions.
            division_streams = {
                name.strip() for name in (student.get("stream") or "").split(",") if name.strip()
            }
            class_streams = {
                name.strip() for name in (student.get("class_stream") or "").split(",") if name.strip()
            }
            streams_by_student[student["id"]] = division_streams or (
                class_streams if len(class_streams) == 1 else set()
            )
    streams = sorted(
        {name for names in streams_by_student.values() for name in names},
        key=str.casefold,
    )
    stream = params.get("stream", "")
    if stream not in streams:
        stream = ""

    stream_students = [
        student
        for student in class_students
        if not stream or stream in streams_by_student[student["id"]]
    ]
    division_labels = {
        str(student["division_id"]): student["raw_division"] or student["division"]
        for student in stream_students
        if student["division_id"] is not None
    }
    division_options = sorted(division_labels.items(), key=lambda option: ds.natural(option[1]))
    selected_division = params.get("div", "")
    if selected_division not in division_labels:
        selected_division = ""

    students = {
        student["id"]: student
        for student in stream_students
        if not selected_division or str(student["division_id"]) == selected_division
    }
    records = [row for row in data["records"] if row["student_id"] in students]
    division_marks = by_subject_division(records, data)
    subjects = sorted({name for name, _ in division_marks}, key=str.casefold)
    subject = params.get("subject")
    if subject not in subjects:
        subject = next(iter(subjects), "")

    marks_by_student = defaultdict(list)
    for row in records:
        if row["subject"] == subject and row["pct"] is not None:
            marks_by_student[row["student_id"]].append(row["pct"])

    rankings = [
        {**students[student_id], "percentage": mean(percentages)}
        for student_id, percentages in marks_by_student.items()
    ]
    top_students = sorted(
        rankings, key=lambda row: (-row["percentage"], row["name"].casefold(), row["id"])
    )[:5]
    support_students = sorted(
        rankings, key=lambda row: (row["percentage"], row["name"].casefold(), row["id"])
    )[:5]

    # Keep the chart on its original unfiltered default class for the selected year.
    chart_students = {student["id"] for student in ds.students_in(data, cls=default_class)} if default_class else set()
    chart_records = [row for row in data["records"] if row["student_id"] in chart_students and row["pct"] is not None]
    chart_marks = by_subject_division(chart_records, data)
    charts = []
    if chart_marks:
        chart_subjects = sorted({name for name, _ in chart_marks}, key=str.casefold)
        divisions = sorted({division for _, division in chart_marks}, key=ds.natural)
        charts.append(chart(
            "teacher-division-performance",
            "Subject Performance Across Divisions",
            "Compare average student performance across divisions.",
            bar(chart_subjects, [
                (f"Division {division}", [
                    ds.avg(chart_marks[name, division]) if (name, division) in chart_marks else None
                    for name in chart_subjects
                ])
                for division in divisions
            ]),
            tall=True,
        ))

    # The rankings' class, stream, division and subject parameters never scope this card.
    subject_name, points = division_points(charts[0]) if charts else ("", ())
    chart_insight = recorded(
        "teacher.analysis.division_chart", "same_subject_division_mark_average",
        f"{subject_name} across divisions", points,
        detail="Largest displayed gap for the same subject in the default class.",
    )
    # Use the selected subject for the chart's statistical insight toggle.
    selected_points = tuple(
        (f"Division {division}", ds.avg(chart_marks[subject, division]))
        for division in divisions
        if (subject, division) in chart_marks
    ) if charts and subject else ()

    chart_insight = recorded(
        "teacher.analysis.division_chart", "same_subject_division_mark_average",
        f"{subject} across divisions" if subject else "Subject across divisions",
        selected_points,
        detail=f"Division averages for {subject} in the default class." if subject else "",
    )
    history = History(school_id, years, year)
    if charts and history and default_class:
        earlier = history.comparable_marks(
            data, chart_records, history.roster(cls=default_class),
            group=lambda row, dataset: (row["subject"], dataset["students"][row["student_id"]]["division"]),
        )
        if earlier:
            old_marks = by_subject_division(earlier, history.previous_data)
            match = largest_change({key: ds.avg(marks) for key, marks in old_marks.items()},
                                   {key: ds.avg(marks) for key, marks in chart_marks.items()})
            if match:
                (subject_name, division_name), old, new = match
                chart_insight = recorded(
                    "teacher.analysis.division_chart", "same_subject_division_mark_average",
                    f"{subject_name}, Division {division_name}", history.count_points(old, new),
                    detail="Largest recorded year-to-year change with matching assessment coverage in the default class.",
                    outcome="The two years may include different students.",
                )

    return {
        "years": years,
        "year": year,
        "classes": classes,
        "selected_class": selected_class,
        "streams": streams,
        "stream": stream,
        "division_options": division_options,
        "selected_division": selected_division,
        "subjects": subjects,
        "subject": subject,
        "charts": charts,
        "teacher_chart_insight": chart_insight,
        "ranking_evaluated": len(rankings),
        "top_students": top_students,
        "support_students": support_students,
    }

def _build_teacher_profile_ai_summary(teacher, school_id, selected_year, dropdown_years=None):
    """
    Dynamically evaluates the selected teacher's subjects, average percentages,
    and overall activeness (Homework, Remedial, Substitution) for the selected
    academic year and all previous academic years available in the dropdown.
    """
    if not teacher or not school_id:
        return [], "Past Academic Years"

    school_years, _ = ds.academic_years(school_id)
    base_years = list(dropdown_years) if dropdown_years is not None else list(school_years)

    if selected_year and getattr(selected_year, "start_date", None):
        candidate_years = [
            yr for yr in base_years
            if getattr(yr, "start_date", None) and yr.start_date <= selected_year.start_date
        ]
    else:
        candidate_years = base_years

    if not candidate_years:
        return [], "Past Academic Years"

    candidate_years = sorted(
        candidate_years,
        key=lambda yr: (yr.start_date, yr.pk),
        reverse=True,
    )
    candidate_ids = [yr.pk for yr in candidate_years]
    teacher_name = (teacher.name or "The teacher").strip()

    # --- Helper: Build Teacher Activeness bullets across all eligible dropdown years ---
    def _build_activeness_block(year_ids):
        # 1. Homework totals (across selected + previous dropdown years)
        hw_stats = Homework.objects.filter(
            Q(school_id=school_id) | Q(school__isnull=True),
            teacher=teacher,
            academic_year_id__in=year_ids,
        ).aggregate(
            total=Count("pk"),
            completed=Count("pk", filter=Q(status=Homework.Status.COMPLETED)),
            pending=Count("pk", filter=Q(status=Homework.Status.PENDING)),
        )
        hw_total = hw_stats["total"] or 0
        hw_completed = hw_stats["completed"] or 0
        hw_pending = hw_stats["pending"] or 0

        if hw_total == 0:
            hw_line = f"Up to date, {teacher_name} has not assigned any homework to any of the classes."
        else:
            hw_task_word = "homework task" if hw_total == 1 else "homework tasks"
            hw_line = (
                f"Up to date, {teacher_name} has assigned a total of {hw_total} {hw_task_word}, "
                f"with {hw_completed} completed and {hw_pending} currently pending."
            )

        # 2. Remedial totals (total remedial records & total students covered)
        rem_stats = Remedial.objects.filter(
            Q(school_id=school_id) | Q(school__isnull=True),
            teacher=teacher,
            division__academic_year_id__in=year_ids,
        ).aggregate(
            total_remedials=Count("pk"),
            total_students=Count("student_id", distinct=True),
        )
        rem_total = rem_stats["total_remedials"] or 0
        rem_students = rem_stats["total_students"] or 0

        if rem_total == 0:
            rem_line = f"{teacher_name} is not taking remedial sessions for any class."
        else:
            rem_word = "remedial session" if rem_total == 1 else "remedial sessions"
            stu_word = "student" if rem_students == 1 else "students"
            rem_line = (
                f"{teacher_name} has conducted a total of {rem_total} {rem_word} "
                f"covering {rem_students} {stu_word}."
            )

        # 3. Substitution totals
        sub_total = TeacherSubstitute.objects.filter(
            Q(school_id=school_id) | Q(school__isnull=True),
            teacher=teacher,
            division__academic_year_id__in=year_ids,
        ).count()

        if sub_total == 0:
            sub_line = f"{teacher_name} has not taken any substitution classes to date."
        else:
            sub_word = "substitution class" if sub_total == 1 else "substitution classes"
            sub_line = f"{teacher_name} has taken a total of {sub_total} {sub_word} to date."

        has_any_activity = (hw_total > 0) or (rem_total > 0) or (sub_total > 0)
        return {
            "tag": "Teacher Activeness",
            "tone": "good" if has_any_activity else "info",
            "bullets": [hw_line, rem_line, sub_line],
        }

    activeness_point = _build_activeness_block(candidate_ids)

    # --- Subject & Percentage Evaluation ---
    subj_qs = (
        school_subject_assignments(school_id)
        .filter(
            teacher=teacher,
            academic_year_id__in=candidate_ids,
            division__academic_year_id=F("academic_year_id"),
            class_ref_id=F("division__class_ref_id"),
        )
        .select_related("class_ref", "division", "subject_master")
    )

    subj_map = {}
    year_has_assignments = set()
    for sub in subj_qs:
        if not sub.subject_master:
            continue
        subj_map[sub.pk] = {
            "year_id": sub.academic_year_id,
            "subject": sub.subject_master.name.strip(),
            "class_name": sub.class_ref.name.strip() if sub.class_ref else "",
            "division_name": sub.division.name.strip() if sub.division else "",
        }
        year_has_assignments.add(sub.academic_year_id)

    if not subj_map:
        chronological_candidates = list(reversed(candidate_years))
        fallback_window = (
            f"{chronological_candidates[0].name} – {chronological_candidates[-1].name}"
            if len(chronological_candidates) > 1
            else chronological_candidates[0].name
        )
        return [activeness_point], fallback_window

    mark_stats = (
        Mark.objects.filter(
            Q(school_id=school_id) | Q(school__isnull=True),
            exam_subject__subject_id__in=list(subj_map.keys()),
            percentage__isnull=False,
            is_present="Y",
        )
        .values("exam_subject__subject_id")
        .annotate(avg_pct=Avg("percentage"), mark_count=Count("id"))
    )
    pct_by_subj_id = {
        row["exam_subject__subject_id"]: (round(float(row["avg_pct"]), 1), row["mark_count"])
        for row in mark_stats
    }

    collected_years = []
    for yr in candidate_years:
        if len(collected_years) >= 5:
            break
        if yr.pk in year_has_assignments:
            collected_years.append(yr)

    if not collected_years:
        return [activeness_point], "Past Academic Years"

    collected_years.reverse()
    active_year_ids = [yr.pk for yr in collected_years]
    year_names = {yr.pk: yr.name for yr in collected_years}
    yr_count = len(active_year_ids)
    window_label = (
        f"{year_names[active_year_ids[0]]} – {year_names[active_year_ids[-1]]}"
        if yr_count > 1
        else year_names[active_year_ids[0]]
    )

    yr_subj_entries = defaultdict(lambda: defaultdict(list))
    for sub_id, info in subj_map.items():
        y_id = info["year_id"]
        if y_id not in year_names:
            continue
        avg_val, cnt = pct_by_subj_id.get(sub_id, (None, 0))
        yr_subj_entries[y_id][info["subject"]].append(
            (info["class_name"], info["division_name"], avg_val, cnt)
        )

    def _subj_year_avg(entries):
        weighted = sum(a * c for _, _, a, c in entries if a is not None and c > 0)
        total_c = sum(c for _, _, a, c in entries if a is not None and c > 0)
        if total_c > 0:
            return round(weighted / total_c, 1)
        plain = [a for _, _, a, _ in entries if a is not None]
        return round(sum(plain) / len(plain), 1) if plain else None

    def _format_class_scopes(entries):
        by_class = defaultdict(set)
        for cls_name, div_name, _, _ in entries:
            if cls_name:
                by_class[cls_name].add(div_name)
        formatted = []
        for cls_name in sorted(by_class.keys(), key=ds.natural):
            divs = sorted({d for d in by_class[cls_name] if d}, key=ds.natural)
            if divs:
                formatted.append(f"{cls_name} ({', '.join(divs)})")
            else:
                formatted.append(cls_name)
        return formatted

    current_yr_id = active_year_ids[-1]
    current_yr_name = year_names[current_yr_id]

    # 1. Currently Teaching Subjects & Percentages
    cur_subjects = yr_subj_entries.get(current_yr_id, {})
    cur_rows = []
    for subj_name in sorted(cur_subjects.keys(), key=str.casefold):
        entries = cur_subjects[subj_name]
        s_avg = _subj_year_avg(entries)
        scopes = _format_class_scopes(entries)
        cur_rows.append({
            "subject": subj_name,
            "scopes": scopes,
            "avg": f"{s_avg}%" if s_avg is not None else "Pending",
            "has_marks": s_avg is not None,
        })

    # 2. Previous Years' Subjects & Percentages
    prev_year_ids = active_year_ids[:-1]
    prev_rows = []
    if prev_year_ids:
        prev_subj_history = defaultdict(list)
        for y_id in prev_year_ids:
            for subj_name, entries in yr_subj_entries.get(y_id, {}).items():
                prev_subj_history[subj_name].append((year_names[y_id], _subj_year_avg(entries)))

        for subj_name in sorted(prev_subj_history.keys(), key=str.casefold):
            yr_points = prev_subj_history[subj_name]
            valid_vals = [v for _, v in yr_points if v is not None]
            multi_avg = f"{round(sum(valid_vals) / len(valid_vals), 1)}%" if valid_vals else "—"
            short_trail = " → ".join(
                f"'{str(y_lbl)[2:4]}: {v}%" if v is not None else f"'{str(y_lbl)[2:4]}: —"
                for y_lbl, v in yr_points
            )
            prev_rows.append({
                "subject": subj_name,
                "trail": short_trail,
                "avg": multi_avg,
            })

    # 3. Year-by-Year Subject & Percentage History
    yearly_groups = []
    for y_id in reversed(active_year_ids):
        sub_dict = yr_subj_entries.get(y_id, {})
        if not sub_dict:
            continue
        items = []
        for subj_name in sorted(sub_dict.keys(), key=str.casefold):
            entries = sub_dict[subj_name]
            s_avg = _subj_year_avg(entries)
            scopes = _format_class_scopes(entries)
            items.append({
                "subject": subj_name,
                "scope": ", ".join(scopes),
                "avg": f"{s_avg}%" if s_avg is not None else "No marks",
            })
        yearly_groups.append({
            "year": year_names[y_id],
            "items": items,
        })

    points = [
        {
            "tag": f"Currently Teaching ({current_yr_name})",
            "tone": "good",
            "current_block": {
                "rows": cur_rows,
            },
        },
        {
            "tag": f"Previous Years' Performance ({yr_count}-Year Window)",
            "tone": "info",
            "prev_block": {
                "rows": prev_rows,
                "empty_msg": (
                    f"No subjects recorded in the prior {len(prev_year_ids)} academic year(s)."
                    if prev_year_ids else "No earlier academic year assignments found."
                ),
            },
        },
        {
            "tag": "Year-by-Year Subject & Percentage History",
            "tone": "info",
            "yearly_block": yearly_groups,
        },
        activeness_point,
    ]

    return points, window_label