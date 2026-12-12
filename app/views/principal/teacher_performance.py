"""Historical subject marks and remedial needs for a Principal's selected division."""
from collections import defaultdict
from decimal import Decimal
from statistics import mean

from django.db.models import F, Q

from app.models import Division, Mark, Remedial, StudentEnrollment, Subject
from app.statistical_engine import percentage
from app.views.principal import dataset as ds
from app.views.principal.dashboard import PASS, finish, login_required
from app.views.principal.teacher_colours import assign_teacher_colours


def teacher_palette(school_id):
    # Use the complete history so switching filters or academic years cannot
    # change which teachers are considered together.
    rows = school_subjects(school_id).filter(teacher__school_id=school_id).values_list(
        "class_ref__name", "class_ref__stream", "division__name",
        "subject_master__subject_type", "division__academic_year_id",
        "subject_master__name", "teacher_id", "teacher__name", "division__academic_year__start_date",
    )
    subjects = defaultdict(lambda: defaultdict(set))
    years = set()
    for grade, stream, division, kind, year, subject, teacher_id, teacher, start in rows.iterator():
        if start and all(value and value.strip() for value in (grade, division, kind, subject, teacher)):
            group = (grade.strip(), (stream or "").strip(), division.strip(), kind.strip())
            subjects[group][year, subject.strip().casefold()].add(teacher_id)
            years.add((start, year))

    # Compare teachers within each possible five-year view. A subject with
    # ambiguous attribution displays N/A and contributes no colour badge.
    year_ids = [year for _, year in sorted(years)]
    groups = set()
    recent_groups = set()
    default_class_groups = set()
    class_keys = {key[:2] for key in subjects}
    default_class = min(class_keys, key=lambda key: (ds.natural(key[0]), key[1].casefold(), key),
                        default=None)
    for key, assignments in subjects.items():
        by_year = defaultdict(set)
        for (year, _), ids in assignments.items():
            if len(ids) == 1:
                by_year[year].update(ids)
        for end in range(min(5, len(year_ids)), len(year_ids) + 1):
            group = set().union(*(by_year[year] for year in year_ids[max(0, end - 5):end]))
            if group:
                ordered_group = tuple(sorted(group))
                groups.add(ordered_group)
                if end == len(year_ids):
                    recent_groups.add(ordered_group)
                    if key[:2] == default_class and key[3].casefold() == "scholastic":
                        default_class_groups.add(ordered_group)
    return assign_teacher_colours(tuple(sorted(groups)), frozenset(recent_groups),
                                  frozenset(default_class_groups))


@login_required
def teacher_performance(request):
    school_id = request.principal.school_id
    configured_years, active = ds.academic_years(school_id)
    filters = ds.Filters({}, active, configured_years)
    current = next((year for year in configured_years if str(year.id) == active), None)
    years = sorted(
        (year for year in configured_years if current and year.start_date <= current.start_date),
        key=lambda year: (year.start_date, year.id),
    )[-5:]
    year_ids = [year.id for year in years]

    # Imported class and division IDs can change each year. Match the class name,
    # class stream and division name within this school across the selected years.
    divisions = list(Division.objects.filter(
        Q(school_id=school_id) | Q(school__isnull=True),
        academic_year_id__in=year_ids,
        class_ref__school_id=school_id,
    ).order_by("academic_year__start_date", "pk").values_list(
        "id", "class_ref_id", "class_ref__name", "class_ref__stream", "name",
    ))
    classes = {}
    by_class = defaultdict(lambda: defaultdict(set))
    for division_id, class_id, name, stream, division in divisions:
        key = ((name or "").strip(), (stream or "").strip())
        if key[0] and division.strip():
            classes[key] = str(class_id)
            by_class[key][division.strip()].add(division_id)

    class_keys = sorted(classes, key=lambda key: (ds.natural(key[0]), key[1].casefold()))
    selected_class = next(
        (key for key in class_keys if classes[key] == request.GET.get("cls")),
        next((key for key in class_keys if key[0] == "1"), class_keys[0] if class_keys else None),
    )
    division_options = sorted(by_class[selected_class], key=ds.natural) if selected_class else []
    selected_division = request.GET.get("div")
    if selected_division not in division_options:
        selected_division = next(iter(division_options), "")
        if selected_class and selected_class[0] == "1" and "A" in division_options:
            selected_division = "A"

    performance, remedial = [], []
    subject_types = []
    selected_type = ""
    if selected_division:
        division_ids = by_class[selected_class][selected_division]
        assignments = subject_assignments(school_id, division_ids)
        subject_types = sorted({row[3] for row in assignments if row[3]}, key=lambda name: (name.casefold(), name))
        requested_type = request.GET.get("stype")
        if requested_type in subject_types:
            selected_type = requested_type
        elif subject_types:
            selected_type = next(
                (name for name in subject_types if name.casefold() == "scholastic"), subject_types[0],
            )
        if selected_type:
            performance, remedial = division_history(
                school_id, year_ids, division_ids, [row for row in assignments if row[3] == selected_type],
            )

    context = {
        "F": filters,
        "years": years,
        "history_column_count": 2 + 2 * len(years),
        "class_options": [
            (classes[key], f"{key[0]} ({key[1]})" if key[1] else key[0]) for key in class_keys
        ],
        "selected_class": classes.get(selected_class),
        "division_options": division_options,
        "selected_division": selected_division,
        "subject_types": subject_types,
        "selected_type": selected_type,
        "tables": [
            ("Subject-wise Teacher Performance", performance, "No subject records for this selection."),
            ("Subject-wise Remedial Support History", remedial, "No remedial needs were identified in the available records."),
        ],
    }
    return finish(request, "Teacher Performance", "principal/teacher_performance.html",
                  context, {"unmapped_marks": 0}, filters)


def school_subjects(school_id):
    return Subject.objects.filter(
        Q(school_id=school_id) | Q(school__isnull=True),
        Q(division__school_id=school_id) | Q(division__school__isnull=True),
        Q(subject_master__school_id=school_id) | Q(subject_master__school__isnull=True),
        Q(academic_year_id=F("division__academic_year_id")) | Q(academic_year__isnull=True),
        division__class_ref__school_id=school_id,
        class_ref_id=F("division__class_ref_id"),
    )


def subject_assignments(school_id, division_ids):
    rows = school_subjects(school_id).filter(division_id__in=division_ids).values_list(
        "id", "division__academic_year_id", "subject_master__name", "subject_master__subject_type",
        "teacher_id", "teacher__school_id", "teacher__name",
    ).order_by("id")
    return [
        (pk, year, subject.strip(), (kind or "").strip(), teacher_id, teacher_school, teacher_name)
        for pk, year, subject, kind, teacher_id, teacher_school, teacher_name in rows
        if subject and subject.strip()
    ]


def division_history(school_id, year_ids, division_ids, assignments):
    # Use the same authoritative enrolment as the Principal dataset: the last
    # school enrolment for a student in a year. Check this before choosing a division.
    enrollments = StudentEnrollment.objects.filter(
        Q(student__school_id=school_id) | Q(student__school__isnull=True),
        Q(division__school_id=school_id) | Q(division__school__isnull=True),
        school_id=school_id,
        academic_year_id__in=year_ids,
        division__academic_year_id=F("academic_year_id"),
        division__class_ref__school_id=school_id,
    ).order_by("id").values_list("academic_year_id", "student_id", "id", "division_id")
    latest = {(year, student): (pk, division) for year, student, pk, division in enrollments.iterator()}
    roster = defaultdict(set)
    selected_enrollments = {}
    for (year, student), (pk, division) in latest.items():
        if division in division_ids:
            roster[year].add(student)
            selected_enrollments[pk] = student

    assignment_keys = {}
    attributed_assignments = set()
    names = {}
    teachers = defaultdict(dict)
    for pk, year, name, _, teacher_id, teacher_school, teacher_name in assignments:
        subject_key = name.casefold()
        key = (year, subject_key)
        assignment_keys[pk] = key
        names[subject_key] = name
        # A teacher's current active status does not invalidate a historical assignment.
        candidates = teachers[key]
        if teacher_school == school_id and teacher_name and teacher_name.strip():
            candidates[teacher_id] = teacher_name.strip()
            attributed_assignments.add(pk)

    marks_by_student = subject_marks(school_id, selected_enrollments, assignment_keys, attributed_assignments)
    support = defaultdict(set)
    recorded_cases = Remedial.objects.filter(
        school_id=school_id,
        division_id__in=division_ids,
        class_ref_id=F("division__class_ref_id"),
        subject_id__in=assignment_keys,
        subject__division_id=F("division_id"),
    ).values_list("subject_id", "student_id").distinct()
    for assignment, student in recorded_cases:
        key = assignment_keys[assignment]
        if student in roster[key[0]]:
            support[key].add(student)

    colours = teacher_palette(school_id) if attributed_assignments else {}
    performance_rows, remedial_rows = [], []
    for subject in sorted(names, key=lambda key: ds.natural(names[key])):
        performance, remedial = [], []
        needs_support = False
        for year in year_ids:
            key = (year, subject)
            if key not in teachers:
                performance.append(None)
                remedial.append(None)
                continue

            candidates = teachers[key]
            teacher_id, teacher = next(iter(candidates.items())) if len(candidates) == 1 else (None, None)
            scores = marks_by_student.get(key, {})
            colour = colours.get(teacher_id)
            performance.append(history_cell(teacher, mean(scores.values()) if scores else None, colour))
            recipients = support[key] | {student for student, score in scores.items() if round(score, 1) < PASS}
            eligible = len(roster[year])
            needs_support |= bool(recipients)
            # An incomplete marks set does not establish that nobody needed support.
            rate = Decimal(100) * len(recipients) / eligible if eligible and (
                recipients or scores.keys() == roster[year]
            ) else None
            remedial.append(history_cell(teacher, rate, colour))

        performance_rows.append(history_row(names[subject], performance))
        if needs_support:
            remedial_rows.append(history_row(names[subject], remedial))
    return performance_rows, remedial_rows


def subject_marks(school_id, enrollments, assignment_keys, attributed_assignments):
    marks = Mark.objects.filter(
        Q(exam_subject__school_id=school_id) | Q(exam_subject__school__isnull=True),
        school_id=school_id,
        student_enrollment_id__in=enrollments,
        exam_subject__subject_id__in=assignment_keys,
        exam_subject__subject__division_id=F("student_enrollment__division_id"),
        exam_subject__exam__school_id=school_id,
        exam_subject__exam__academic_year_id=F("student_enrollment__academic_year_id"),
    ).order_by("id").values_list(
        "student_enrollment_id", "exam_subject_id", "exam_type_id",
        "exam_subject__exam_id", "exam_subject__subject_id", "percentage", "is_present",
    )

    # Match the teacher dashboard's import key. Retain distinct assessment headings,
    # then prefer the historical teacher's assignment over an unassigned duplicate.
    # Conflicting scores at the same attribution level cannot be resolved safely.
    latest_marks = {
        (enrollment, exam_subject, heading): (exam, assignment, score, present)
        for enrollment, exam_subject, heading, exam, assignment, score, present in marks.iterator()
    }
    assessment_scores = defaultdict(lambda: defaultdict(set))
    for (enrollment, _, heading), (exam, assignment, score, present) in latest_marks.items():
        student = enrollments[enrollment]
        key = assignment_keys[assignment]
        assessment_scores[key, student, exam, heading][assignment in attributed_assignments].add(
            score if present == "Y" and percentage(score) else None
        )

    by_student = defaultdict(lambda: defaultdict(list))
    for (key, student, _, _), candidates in assessment_scores.items():
        values = candidates[True] if True in candidates else candidates[False]
        if len(values) == 1 and None not in values:
            by_student[key][student].append(next(iter(values)))
    return {
        key: {student: mean(scores) for student, scores in students.items()}
        for key, students in by_student.items()
    }


def history_cell(teacher, rate, colour):
    if teacher is None and rate is None:
        return None
    cell = {"teacher": teacher if teacher is not None else "N/A", "rate": rate}
    if colour is not None:
        cell["colour"] = colour
    return cell


def history_row(subject, cells):
    # Cells are ordered oldest to newest. A reported zero is a valid endpoint.
    valid = [cell["rate"] for cell in cells if cell and percentage(cell["rate"])]
    change = None
    tone = ""
    if len(valid) >= 2:
        delta = round(valid[-1] - valid[0], 2)
        tone = "positive" if delta > 0 else "negative" if delta < 0 else "zero"
        change = f"{delta:+.2f}%" if delta else "0.00%"
    return {"subject": subject, "cells": cells, "change": change, "tone": tone}
