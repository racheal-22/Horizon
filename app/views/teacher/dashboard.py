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
from django.db.models import Count, Q, Sum

from app.models import Homework, Mark, Remedial, Subject, Teacher, TeacherAttendance, TeacherSubstitute, User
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
    teachers = Teacher.objects.filter(school_id=user.school_id, is_delete="N")
    if user.reg_id is not None:
        matches = teachers.filter(teacher_id=user.reg_id)
    else:
        matches = teachers.filter(email__iexact=user.email).exclude(email="")
    matches = list(matches[:2])
    if len(matches) != 1:
        return {}
    return teacher_profile_for(params, matches[0], login_year)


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


def teacher_profile_for(params, teacher, login_year=None, *, selected_year=None):
    school_id = teacher.school_id
    assignments = school_subject_assignments(school_id).filter(teacher=teacher)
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

    activity = profile_activity(params, teacher, year, school_days, teacher_attendance)
    year_subjects = {row.subject_master_id: row.subject_master for row in rows}.values()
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
        **activity,
        "charts": activity["charts"] + performance_charts,
    }


def profile_activity(params, teacher, year, school_days, attendance):
    year_attendance = (
        attendance.filter(date__range=(year.start_date, year.end_date))
        if year else attendance.none()
    )

    latest_record = year_attendance.order_by("-date", "-pk").first()
    working_days = latest_record.total_working_days if latest_record else None
    present = latest_record.present_days if latest_record else None
    absent = latest_record.absent_days if latest_record else None

    charts = []
    if latest_record and (present is not None or absent is not None):
        cfg = donut(["Present", "Absent"], [present, absent], ["#0f766e", "#e49b81"])
        cfg["options"]["cutout"] = "76%"
        cfg["options"]["plugins"]["legend"]["display"] = False
        charts.append({**chart("profile-attendance", "Attendance", "", cfg), "useDatasetColors": True})

    homework = Homework.objects.filter(
        Q(school_id=teacher.school_id) | Q(school__isnull=True),
        teacher=teacher, academic_year=year,
    ) if year else Homework.objects.none()
    homework_classes = {
        str(pk): f"{name} ({stream})" if stream else name
        for pk, name, stream in homework.exclude(class_ref=None).values_list(
            "class_ref_id", "class_ref__name", "class_ref__stream"
        ).distinct()
    }
    homework_class = params.get("homework_class", "")
    if homework_class in homework_classes:
        homework = homework.filter(class_ref_id=homework_class)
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
        homework = homework.filter(
            Q(subject_master__name=homework_subject)
            | Q(subject_master__isnull=True, subject__subject_master__name=homework_subject)
        )
    else:
        homework_subject = ""
    counts = homework.aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status=Homework.Status.COMPLETED)),
        pending=Count("pk", filter=Q(status=Homework.Status.PENDING)),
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
        charts.append({**chart("profile-homework", "Homework status", "", cfg), "useDatasetColors": True})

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
        "present_days": present,
        "absent_days": absent,
        "homework_counts": counts,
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
        subject_filter |= Q(exam_subject__subject__subject_master__name__iexact=subject.name.strip())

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
    ).order_by("pk").values_list(
        "student_enrollment_id", "exam_subject_id", "exam_type_id",
        "student_enrollment__division_id", "student_enrollment__division__name",
        "percentage", "is_present",
    )

    # Use the import's key so separate marks headings for the same exam are retained.
    latest_marks = {}
    for enrollment_id, exam_subject_id, heading_id, division_id, name, percentage, is_present in marks.iterator():
        latest_marks[enrollment_id, exam_subject_id, heading_id] = (division_id, name, percentage, is_present)

    percentages = defaultdict(list)
    division_names = {}
    for division_id, name, percentage, is_present in latest_marks.values():
        if percentage is not None and is_present == "Y":
            division_names[division_id] = name
            percentages[division_id].append(percentage)
    if not percentages:
        return []

    divisions = sorted(percentages, key=lambda pk: (ds.natural(division_names[pk]), pk))

    # Enrollment points to the imported Division row. Use its class and division
    # to find teacher assignments for the same subject without locking Subject.academic_year.
    teacher_names = defaultdict(set)
    assignment_subject_filter = Q(subject_master=subject)
    if subject.name and subject.name.strip():
        assignment_subject_filter |= Q(subject_master__name__iexact=subject.name.strip())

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


def student_analysis_context(params, school_id):
    years, active_year = ds.academic_years(school_id)
    year = params.get("year", active_year)
    if year not in {str(option.id) for option in years}:
        year = active_year

    data = (
        ds.load_year(year, school_id, marks_only=True)
        if year else {"students": {}, "records": []}
    )
    classes = ds.class_names(data)
    selected_class = params.get("cls")
    if selected_class not in classes:
        selected_class = next(iter(classes), "")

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

    charts = []
    if division_marks:
        divisions = sorted({division for _, division in division_marks}, key=ds.natural)
        charts.append(chart(
            "teacher-division-performance",
            f"Subject Performance for Division {division_labels[selected_division]}"
            if selected_division else "Subject Performance Across Divisions",
            "Average student performance by subject for the selected division."
            if selected_division else "Compare average student performance across divisions.",
            bar(subjects, [
                (f"Division {division}", [
                    ds.avg(division_marks[name, division]) if (name, division) in division_marks else None
                    for name in subjects
                ])
                for division in divisions
            ]),
            tall=True,
        ))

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
        "top_students": top_students,
        "support_students": support_students,
    }
