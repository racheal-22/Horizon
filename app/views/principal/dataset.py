"""Reads the real data from PostgreSQL and builds plain Python records that the pages analyse.

Everything here is a SELECT through the Django ORM (nothing is written). The pages never touch the ORM
directly, they only call the functions below, so the counting rules live in one place:

* one record = one student's percentage in one subject in one exam   (duplicates are removed)
* a missing / non-numeric percentage is "missing", never 0           (a real 0 stays 0)
* a student who has no marks at all is "no data", not "failed"
"""
from collections import defaultdict
import re

from django.conf import settings
from django.db.models import Count, Q
from django.db.models.functions import Trim
from app.dashboard_cache import dashboard_data
from django.db.models import Count, Exists, OuterRef, Q

from app.models import (
    AcademicYear,
    Exam,
    Student,
    StudentEnrollment,
    StudentAttendance,
    AttendanceSession,
    StudentAchievement,
    Mark,
)

SUBJECT_TYPES = ["Scholastic", "Co-Scholastic", "Co-Scholastic_HSC", "Compulsory", "Optional"]
MONTH_ORDER = ["apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec", "jan", "feb", "mar"]


def to_number(value):
    """'82.5' -> 82.5, '' / 'AB' / None -> None. 0 stays 0."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def avg(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else None


def natural(text):
    digits = "".join(c for c in str(text) if c.isdigit())
    return (int(digits) if digits else 10 ** 6, str(text))

ACADEMIC_GROUPS = {
    "Pre-Primary": ("Nursery", "LKG", "UKG"),
    "Primary": ("1", "2", "3", "4"),
    "Secondary 1": ("5", "6", "7"),
    "Secondary 2": ("8", "9", "10"),
    "High School": ("11", "12"),
}


def normalize_class_and_stream(class_name, division_name):
    """
    Supports both school formats dynamically.

    School 1:
        Class = 11
        Division = A - PCM
        Result = Grade 11, Stream PCM, Section A

    School 2:
        Class = 11-Commerce
        Division = A
        Result = Grade 11, Stream Commerce, Section A
    """

    raw_class = str(class_name or "").strip()
    raw_division = str(division_name or "").strip()

    grade = raw_class
    stream = ""
    section = raw_division

    # School 2: Stream is part of the class name.
    class_match = re.match(
        r"^(11|12)\s*[-–—]\s*(.+)$",
        raw_class,
        flags=re.IGNORECASE
    )

    if class_match:
        grade = class_match.group(1)
        stream = class_match.group(2).strip()

    # School 1: Stream is part of the division name.
    elif raw_class in ("11", "12"):

        division_match = re.match(
            r"^(.+?)\s*[-–—]\s*(.+)$",
            raw_division
        )

        if division_match:
            section = division_match.group(1).strip()
            stream = division_match.group(2).strip()

    return {
        "grade": grade,
        "stream": stream,
        "section": section,
        "raw_class": raw_class,
        "raw_division": raw_division,
    }


def academic_years(school_id):
    """Return up to the 5 most recent academic years that have recorded data for a school."""

    if not school_id:
        return [], ""

    has_data = (
        Exists(StudentEnrollment.objects.filter(school_id=school_id, academic_year_id=OuterRef("pk")))
        | Exists(Exam.objects.filter(school_id=school_id, academic_year_id=OuterRef("pk")))
        | Exists(StudentAchievement.objects.filter(school_id=school_id, academic_year_id=OuterRef("pk")))
        | Exists(AttendanceSession.objects.filter(school_id=school_id, academic_year_id=OuterRef("pk")))
    )

    years = list(
        AcademicYear.objects.filter(school_id=school_id)
        .filter(has_data)
        .order_by("-start_date", "-id")[:5]
    )

    if not years:
        years = list(
            AcademicYear.objects.filter(school_id=school_id)
            .order_by("-start_date", "-id")[:5]
        )

    active_year = next(
        (y for y in years if y.is_active),
        years[0] if years else None
    )

    return years, str(active_year.id) if active_year else ""


# ---------------------------------------------------------------- loading



def load_year(year, school_id=None, *, marks_only=False, refresh=False):
    """Load the academic dataset, optionally omitting attendance and achievements."""
    if school_id is None:
        school_id = AcademicYear.objects.filter(
            id=year
        ).values_list("school_id", flat=True).first()

    return dashboard_data(
        "school-marks-v5" if marks_only else "school-year-v5",
        f"{school_id}:{year}",
        lambda: _build_year(year, school_id, marks_only=marks_only),
        refresh=refresh,
    )


def historical_attendance_days(year, school_id, start, end, student_ids):
    """Count dated attendance once per student, excluding conflicting dates."""
    present = Q(label__iexact="Present", is_present=True)
    absent = Q(label__iexact="Absent", is_present=False)
    recognized = Q(label__iexact="Present") | Q(label__iexact="Absent")
    invalid = recognized & ~(present | absent)
    rows = StudentAttendance.objects.filter(
        school_id=school_id, student_enrollment__school_id=school_id,
        student_enrollment__academic_year_id=year, student_enrollment__student_id__in=student_ids,
        session__school_id=school_id,
        session__academic_year_id=year, session__date__range=(start, end),
    ).alias(label=Trim("status")).order_by().values(
        "student_enrollment__student_id"
    ).annotate(
        recognized_dates=Count("session__date", distinct=True, filter=recognized),
        present_or_invalid=Count("session__date", distinct=True, filter=present | invalid),
        absent_or_invalid=Count("session__date", distinct=True, filter=absent | invalid),
    ).values_list("student_enrollment__student_id", "recognized_dates",
                  "present_or_invalid", "absent_or_invalid")
    return {
        sid: (known - absent, known - present)
        for sid, known, present, absent in rows.iterator()
        if 2 * known > present + absent
    }


def historical_achievements(year, school_id):
    return list(StudentAchievement.objects.filter(
        school_id=school_id, academic_year_id=year,
    ).values("student_id", "date", "type"))


def _build_year(year, school_id, *, marks_only=False):

    empty_data = {
        "year": year,
        "students": {},
        "exams": {},
        "records": [],
        "attendance": {},
        "att_by_student": {},
        "attendance_daily_by_student": {},
        "attendance_totals_by_student": {},
        "attendance_sessions": [],
        "achievements": [],
        "subject_key": "relational",
        "unmapped_marks": 0,
    }

    if not school_id:
        return empty_data

    # ---------------------------------------------------------
    # 1. STUDENTS, CLASS AND DIVISION
    # ---------------------------------------------------------

    students = {}

    enrollments = StudentEnrollment.objects.filter(
        Q(student__school_id=school_id) | Q(student__school__isnull=True),
        Q(division__school_id=school_id) | Q(division__school__isnull=True),
        school_id=school_id,
        academic_year_id=year,
        division__academic_year_id=year,
        division__class_ref__school_id=school_id,
    ).select_related(
        "student",
        "division",
        "division__class_ref"
    ).order_by("id")

    for enrollment in enrollments:

        s = enrollment.student
        division = enrollment.division
        cls = division.class_ref if division else None

        full_name = " ".join(
            part for part in [
                s.first_name,
                s.middle_name,
                s.last_name
            ] if part
        ).strip()

        class_name = cls.name if cls else ""
        division_name = division.name if division else ""

        normalized = normalize_class_and_stream(
            class_name,
            division_name
        )

        ambiguous_enrollment = s.id in students
        students[s.id] = {
            "id": s.id,
            "name": full_name,
            "roll": enrollment.roll_number,
            "parent_id": s.parent_id,

            # Original database identifiers
            "class_id": cls.id if cls else None,
            "division_id": division.id if division else None,
            "enrollment_id": enrollment.id,
            "ambiguous_enrollment": ambiguous_enrollment,

            # Normalized filter values
            "class": normalized["grade"],
            "grade": normalized["grade"],
            "stream": normalized["stream"],
            "division": normalized["section"],

            # Stream stored in the Class table
            "class_stream": (
                str(getattr(cls, "stream", "") or "").strip()
                if cls else ""
            ),

            # Original database values retained
            "raw_class": normalized["raw_class"],
            "raw_division": normalized["raw_division"],
        }
    # ---------------------------------------------------------
    # 2. EXAMS
    # ---------------------------------------------------------

    exams = {
        e.id: {
            "id": e.id,
            "name": e.name,
            "term": e.exam_type,
            "exam_type_id": e.exam_type_id,
            "start": e.start_date,
        }
        for e in Exam.objects.filter(
            school_id=school_id,
            academic_year_id=year
        ).select_related("exam_type")
    }

    # ---------------------------------------------------------
    # 3. STUDENT MARKS
    # ---------------------------------------------------------

    mark_qs = Mark.objects.filter(
        Q(exam_subject__school_id=school_id) | Q(exam_subject__school__isnull=True),
        Q(exam_subject__subject__school_id=school_id) | Q(exam_subject__subject__school__isnull=True),
        Q(exam_subject__subject__subject_master__school_id=school_id)
        | Q(exam_subject__subject__subject_master__school__isnull=True),
        Q(exam_subject__subject__division__school_id=school_id)
        | Q(exam_subject__subject__division__school__isnull=True),
        school_id=school_id,
        student_enrollment__school_id=school_id,
        student_enrollment__academic_year_id=year,
        exam_subject__exam__school_id=school_id,
        exam_subject__exam__academic_year_id=year,
        exam_subject__subject__class_ref__school_id=school_id,
        exam_subject__subject__division__class_ref__school_id=school_id,
    ).select_related(
        "student_enrollment",
        "exam_subject__exam",
        "exam_subject__subject__subject_master"
    ).order_by("id")

    seen = {}
    unmapped = 0

    for r in mark_qs.values(
        "id",
        "student_enrollment__student_id",
        "exam_subject__exam_id",
        "exam_subject__subject_id",
        "exam_subject__subject__subject_master_id",
        "exam_subject__subject__subject_master__name",
        "exam_subject__subject__subject_master__subject_type",
        "percentage",
        "is_present",
        "student_enrollment_id",
    ).iterator(chunk_size=5000):

        student_id = r["student_enrollment__student_id"]
        exam_id = r["exam_subject__exam_id"]
        subject_id = r["exam_subject__subject_id"]

        if student_id not in students or exam_id not in exams:
            continue

        subject_name = r[
            "exam_subject__subject__subject_master__name"
        ]

        subject_type = r[
            "exam_subject__subject__subject_master__subject_type"
        ]

        if not subject_name:
            unmapped += 1
            continue

        key = (student_id, exam_id, subject_id)
        prior = seen.get(key)
        pct = to_number(r["percentage"])
        valid = r["is_present"] == "Y" and r["student_enrollment_id"] == students[student_id]["enrollment_id"]
        seen[key] = {
            "subject_assignment_id": subject_id,
            "student_id": student_id,
            "exam_id": exam_id,
            "subject": subject_name,
            "type": (subject_type or "").strip(),
            "pct": pct,
            "subject_master_id": r["exam_subject__subject__subject_master_id"],
            "valid_for_statistics": valid and (
                prior is None or (prior["valid_for_statistics"] and prior["pct"] == pct)
            ),
        }

    records = list(seen.values())
    if marks_only:
        return {
            "students": students,
            "exams": exams,
            "records": records,
            "unmapped_marks": unmapped,
        }

    # ---------------------------------------------------------
    # 4. INDIVIDUAL STUDENT ATTENDANCE
    # ---------------------------------------------------------

    attendance = defaultdict(lambda: [0, 0])

    att_by_student = defaultdict(
        lambda: defaultdict(lambda: [0, 0])
    )

    attendance_daily_by_student = defaultdict(list)

    attendance_totals_by_student = {}

    attendance_qs = StudentAttendance.objects.filter(
        school_id=school_id,
        student_enrollment__school_id=school_id,
        student_enrollment__academic_year_id=year,
        session__school_id=school_id,
        session__academic_year_id=year,
    ).order_by(
        "session__date", "id"
    )

    for a in attendance_qs.values(
        "id",
        "student_enrollment__student_id",
        "session__date",
        "status",
        "is_present",
        "present_days",
        "absent_days",
        "total_school_days",
        "attendance_percentage",
        "absent_percentage",
    ).iterator():

        student_id = a["student_enrollment__student_id"]

        if student_id not in students:
            continue

        date = a["session__date"]

        if not date:
            continue

        month = date.strftime("%b").lower()

        present = a["is_present"]

        if present is None:
            present = str(a["status"]).strip().lower() == "present"

        # School-wide individual attendance
        attendance[month][1] += 1

        if present:
            attendance[month][0] += 1

        # Individual student's monthly attendance
        att_by_student[student_id][month][1] += 1

        if present:
            att_by_student[student_id][month][0] += 1

        # Individual daily attendance history
        attendance_daily_by_student[student_id].append({
            "date": date,
            "status": a["status"],
            "is_present": present,
        })

        # Latest cumulative attendance figures for the student
        attendance_totals_by_student[student_id] = {
            "present_days": a["present_days"],
            "absent_days": a["absent_days"],
            "total_school_days": a["total_school_days"],
            "attendance_percentage": to_number(
                a["attendance_percentage"]
            ),
            "absent_percentage": to_number(
                a["absent_percentage"]
            ),
        }

    # ---------------------------------------------------------
    # 5. CLASS / DIVISION ATTENDANCE SESSIONS
    # ---------------------------------------------------------

    attendance_sessions = list(
        AttendanceSession.objects.filter(
            school_id=school_id,
            academic_year_id=year
        ).values(
            "id",
            "date",
            "total_students",
            "total_present",
            "total_absent",
            "attendance_percentage",
            "class_ref__name",
            "division__name",
        )
    )

    # ---------------------------------------------------------
    # 6. STUDENT ACHIEVEMENTS
    # ---------------------------------------------------------

    achievements = []

    for a in StudentAchievement.objects.filter(
        school_id=school_id,
        academic_year_id=year
    ):

        if a.student_id not in students:
            continue

        achievements.append({
            "id": a.id,
            "student_id": a.student_id,
            "title": a.title,
            "type": (a.type or "").strip() or "Unspecified",
            "recorded_type": a.type,
            "level": None,
            "date": a.date,
        })

    # ---------------------------------------------------------
    # 7. FINAL DATA
    # ---------------------------------------------------------

    return {
        "year": year,
        "students": students,
        "exams": exams,
        "records": records,
        "attendance": dict(attendance),
        "att_by_student": {
            sid: dict(months)
            for sid, months in att_by_student.items()
        },
        "attendance_daily_by_student": dict(
            attendance_daily_by_student
        ),
        "attendance_totals_by_student": attendance_totals_by_student,
        "attendance_sessions": attendance_sessions,
        "achievements": achievements,
        "subject_key": "relational",
        "unmapped_marks": unmapped,
    }



# ---------------------------------------------------------------- filtering
class Filters:
    """Validated filter values. Anything that is not a real option is dropped, never trusted."""

    def __init__(self, data, year, years, subject_type=False):
        requested_year = str(data.get("year") or "").strip()

        valid_years = {str(y.id) for y in years}

        self.year = requested_year if requested_year in valid_years else str(year or "")
        self.cls = (data.get("cls") or "").strip()
        self.div = (data.get("div") or "").strip()
        self.stream = (data.get("stream") or "").strip()
        self.student = int(data["student"]) if str(data.get("student", "")).isdigit() else None
        self.exam = int(data["exam"]) if str(data.get("exam", "")).isdigit() else None
        st = (data.get("stype") or "").strip()
        self.stype = st if (subject_type and st in SUBJECT_TYPES) else ""
        self.bad_stype = bool(subject_type and st and st not in SUBJECT_TYPES)

    def query(self, **over):
        from urllib.parse import urlencode
        d = {
            "year": self.year,
            "cls": self.cls,
            "div": self.div,
            "stream": self.stream,
            "student": self.student or "",
            "stype": self.stype,
            "exam": self.exam or ""
        }
        d.update(over)
        return urlencode({k: v for k, v in d.items() if v not in ("", None)})


def _student_stream_values(student):
    """
    Return the stream names available for a student.
    Uses normalized stream first and class_stream as a fallback.
    Supports comma-separated stream values.
    """
    values = set()

    for source in (
        student.get("stream"),
        student.get("class_stream"),
    ):
        raw = str(source or "").strip()

        if raw:
            for item in raw.split(","):
                item = item.strip()
                if item:
                    values.add(item.casefold())

    return values




def students_in(D, cls="", div="", stream="", grades=None):

    def student_stream_values(s):
        values = set()

        for source in (
            s.get("stream", ""),
            s.get("class_stream", ""),
        ):
            source = str(source or "").strip()

            if source:
                for item in source.split(","):
                    item = item.strip()
                    if item:
                        values.add(item)

        return values

    grade_set = (
        {str(g).strip() for g in grades}
        if grades
        else None
    )

    out = []

    for s in D["students"].values():

        if cls and str(s.get("class", "")).strip() != str(cls).strip():
            continue

        if div and str(s.get("division", "")).strip() != str(div).strip():
            continue

        if grade_set and str(s.get("grade", "")).strip() not in grade_set:
            continue

        if stream and stream not in student_stream_values(s):
            continue

        out.append(s)

    return sorted(
        out,
        key=lambda s: (
            natural(s["class"]),
            s.get("stream", ""),
            s["division"],
            natural(s["roll"] or ""),
            s["name"]
        )
    )



def records_for(D, F):

    ids = {
        s["id"]
        for s in students_in(
            D,
            F.cls,
            F.div,
            F.stream,
            grades=getattr(F, "stream_grades", None)
        )
    }

    if F.student:
        ids &= {F.student}

    return [
        r for r in D["records"]
        if r["student_id"] in ids
        and (not F.stype or r["type"] == F.stype)
        and (not F.exam or r["exam_id"] == F.exam)
    ]

def class_names(D):
    return sorted(
        {
            s["class"]
            for s in D["students"].values()
            if s["class"]
        },
        key=natural
    )


def division_names(D, cls=""):
    return sorted({
        s["division"]
        for s in D["students"].values()
        if s["division"]
        and (not cls or s["class"] == cls)
    })


def stream_names(D, grades=None):

    grades = {
        str(g).strip()
        for g in (grades or ["11", "12"])
    }

    available_streams = set()

    for student in D["students"].values():

        grade = str(student.get("grade", "")).strip()

        if grade not in grades:
            continue

        sources = (
            student.get("stream", ""),
            student.get("class_stream", ""),
        )

        for source in sources:

            source = str(source or "").strip()

            if not source:
                continue

            for item in source.split(","):
                item = item.strip()

                if item:
                    available_streams.add(item)

    return sorted(available_streams, key=str.casefold)

def attendance_series(att):
    months = sorted(
        att,
        key=lambda m: MONTH_ORDER.index(m)
        if m in MONTH_ORDER else 99
    )

    values = [
        round(att[m][0] * 100 / att[m][1], 1)
        if att[m][1] else 0
        for m in months
    ]

    return months, values


def student_overall(D, student_ids, recs):
    """student_id -> average percentage across that student's records (students with no marks are absent)."""
    per = defaultdict(list)
    for r in recs:
        if r["pct"] is not None and r["student_id"] in student_ids:
            per[r["student_id"]].append(r["pct"])
    return {sid: avg(v) for sid, v in per.items()}
