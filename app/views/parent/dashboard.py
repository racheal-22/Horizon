
from django.core import signing
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from app.count_display import count_with_share
from app.dashboard_cache import dashboard_data
from app.historical_comparisons import History
from app.interpretation_placement import insufficient, range_points, recorded
from app.statistical_engine import percentage
from app.statistical_reports import attendance_summary
from app.views.principal import dataset as principal_dataset
from collections import OrderedDict
from collections import Counter
import json
import logging
from .analytics import (
    get_subject_performance_analytics,
    get_subject_growth_analytics,

)
from app.models import (
    User,
    Exam,
    Parent,
    Student,
    AcademicYear,
    StudentEnrollment,
    StudentYearSummary,
    Mark,
    StudentAchievement,
    Project,
    BookIssue,RemedialSession,
)
#from .ai import build_career_context
from .ai import (
    answer_dashboard_question,
    build_career_context,
    get_background_career_guidance,
    read_background_career_guidance,
)

logger = logging.getLogger(__name__)
# 1 Finds the logged-in parent user
# Before displaying the Parent Dashboard, Django needs to check:
# - Is someone logged in?
# - If yes, who is that user?
# - Is that user a parent?
def get_logged_in_user(request):

    user_id = request.session.get("user_id")

    if not user_id:
        return None

    return User.objects.filter(
        id=user_id,
        role="P"
    ).first()

# 2 Finds the corresponding Parent record

def get_parent(user):

    if not user:
        return None

    return Parent.objects.filter(
        unique_user_id=str(user.reg_id),
        school=user.school
    ).first()

# 3	Retrieves the parent's children

def get_children(parent, school):

    return Student.objects.filter(
        parent=parent,
        school=school
    ).order_by(
        "first_name",
        "last_name"
    )

#  4 Removes duplicate child names

def get_unique_children(children):

    unique_children = []
    seen = set()

    for child in children:

        name = (
            f"{child.first_name} "
            f"{child.last_name}"
        ).strip()

        if name not in seen:

            unique_children.append({
                "name": name
            })

            seen.add(name)

    return unique_children

# 5 Determines which child is selected

def get_selected_child_name(
    request,
    unique_children
):

    child_name = request.GET.get(
        "child_name"
    )
# save's child name

    if child_name:

        request.session[
            "child_name"
        ] = child_name

        return child_name
# If no child name is present in the URL, check the session

    child_name = request.session.get(
        "child_name"
    )
# If a previously selected child exists, the function returns that name.

    if child_name:
        return child_name
# If there is no saved selection, select the first child

    if unique_children:

        return unique_children[0]["name"]

    return None

# 6 Retrieves available academic years

def get_academic_years():

    active_year = AcademicYear.objects.filter(is_active=True).first()
    if not active_year:
        return AcademicYear.objects.none()

    return AcademicYear.objects.filter(start_date__lte=active_year.start_date).order_by("-start_date")[:5]

# 7 Determines which academic year is selected

def get_selected_academic_year(request):

    year_id = request.GET.get(
        "academic_year_id"
    )

    if year_id:

        request.session[
            "academic_year_id"
        ] = year_id

        return year_id

    year_id = request.session.get(
        "academic_year_id"
    )

    if year_id:
        return year_id

    active_year = AcademicYear.objects.filter(
        is_active=True
    ).first()

    if active_year:
        return active_year.id

    return None

# 8 Finds the child associated with the selected academic-year enrollment

def get_student_for_year(

    parent,
    school,
    child_name,
    academic_year_id

):

    if not child_name:
        return None

    name_parts = child_name.split()

    first_name = name_parts[0]

    last_name = " ".join(
        name_parts[1:]
    )

    enrollment = (
        StudentEnrollment.objects
        .select_related(
            "student"
        )
        .filter(
            student__parent=parent,
            student__school=school,
            student__first_name=first_name,
            student__last_name=last_name,
            academic_year_id=academic_year_id
        )
        .first()
    )

    if enrollment:
        return enrollment.student

    return None

# 9 Retrieves the student's enrollment record

def get_enrollment(
    student,
    academic_year_id,
    school
):

    if not student:
        return None

    return (
        StudentEnrollment.objects
        .select_related(
            "division",
            "division__class_ref",
            "academic_year"
        )
        .filter(
            student=student,
            academic_year_id=academic_year_id,
            school=school
        )
        .first()
    )

# 10 Retrieves yearly academic summary information

def get_student_year_summary(
    enrollment
):

    if not enrollment:
        return None

    return StudentYearSummary.objects.filter(
        student_enrollment=enrollment,
        school=enrollment.school
    ).first()

# 11 Retrieves and groups marks subject-wise and exam-wise

def get_subject_wise_marks(enrollment):

    if not enrollment:
        return []

    subjects = OrderedDict()

    marks = Mark.objects.filter(student_enrollment=enrollment, school=enrollment.school).select_related(
        "exam_subject__exam",
        "exam_subject__subject__subject_master",
        "exam_type"
    )

    for mark in marks:

        subject_name = mark.exam_subject.subject.subject_master.name
        exam_name = mark.exam_subject.exam.name
        exam_type_name = mark.exam_type.name if mark.exam_type else "N/A"

        if subject_name not in subjects:
            subjects[subject_name] = {
                "subject_name": subject_name,
                "total_obtained": 0,
                "total_marks": 0,
                "percentage": 0,
                "exams": OrderedDict()
            }

        subject = subjects[subject_name]

        obtained = float(mark.obtained_marks or 0)
        total = float(mark.total_marks or 0)

        subject["total_obtained"] += obtained
        subject["total_marks"] += total

        if exam_name not in subject["exams"]:
            subject["exams"][exam_name] = {
                "exam_name": exam_name,
                "exam_total_obtained": 0,
                "exam_total_marks": 0,
                "exam_percentage": 0,
                "exam_types": []
            }

        exam = subject["exams"][exam_name]

        exam["exam_total_obtained"] += obtained
        exam["exam_total_marks"] += total

        exam["exam_types"].append({
            "exam_type": exam_type_name,
            "obtained": obtained,
            "total": total,
            "percentage": float(mark.percentage or 0)
        })

    result = []

    for subject in subjects.values():

        if subject["total_marks"]:
            subject["percentage"] = round((subject["total_obtained"] / subject["total_marks"]) * 100, 2)

        for exam in subject["exams"].values():
            if exam["exam_total_marks"]:
                exam["exam_percentage"] = round((exam["exam_total_obtained"] / exam["exam_total_marks"]) * 100, 2)

        subject["exams"] = list(subject["exams"].values())
        result.append(subject)

    return result


def get_class_enrollments(enrollment):

    if not enrollment:
        return StudentEnrollment.objects.none()

    return StudentEnrollment.objects.filter(
        division=enrollment.division,
        academic_year=enrollment.academic_year,
        school=enrollment.school
    ).exclude(
        id=enrollment.id
    )

# 13 Retrieves student achievements

def get_achievements(student, school, *, academic_year_id=None):

    achievements = []

    student_achievements = (
        StudentAchievement.objects
        .filter(
            student=student,
            school=school
        )
        .order_by("-date")
    )

    if academic_year_id is not None:
        student_achievements = student_achievements.filter(academic_year_id=academic_year_id)

    for achievement in student_achievements:

        achievements.append({
            "title": achievement.title,
            "category": achievement.type,
            "date": (
                achievement.date.strftime("%d %b %Y")
                if achievement.date else ""
            ),
            "description": achievement.description,
            "awarded_by": "School"
        })
    return achievements

# 14 Retrieves remedial information
def get_remedial_data(enrollment):

    if not enrollment:
        return {
            "is_remedial": False,
            "session_count": 0,
            "subjects": [],
            "primary_remedial_subject": None,
            "primary_remedial_sessions": 0,
            "latest_note": ""
        }

    sessions = (
        RemedialSession.objects
        .filter(
            student_enrollment=enrollment,
            school=enrollment.school
        )
        .select_related(
            "subject__subject_master"
        )
        .order_by("-session_date")
    )

    if not sessions.exists():
        return {
            "is_remedial": False,
            "session_count": 0,
            "subjects": [],
            "primary_remedial_subject": None,
            "primary_remedial_sessions": 0,
            "latest_note": ""
        }

    subject_counter = Counter()

    for session in sessions:

        if (
            session.subject
            and session.subject.subject_master
        ):
            subject_name = (
                session.subject
                .subject_master
                .name
            )

            subject_counter[
                subject_name
            ] += 1

    subject_summary = []

    for subject_name, count in subject_counter.items():

        subject_summary.append({
            "subject": subject_name,
            "sessions": count
        })

    primary_subject = None
    primary_sessions = 0

    if subject_counter:

        primary_subject, primary_sessions = (
            subject_counter.most_common(1)[0]
        )

    latest_session = sessions.first()

    return {

        "is_remedial": True,

        "session_count": sessions.count(),

        "subjects": subject_summary,

        "primary_remedial_subject":
            primary_subject,

        "primary_remedial_sessions":
            primary_sessions,

        "latest_note":
            latest_session.notes or ""
    }

# 15 Retrieves library/book issue information
def get_library_data(student, school):

    issues = (
        BookIssue.objects
        .filter(
            student=student,
            school=school
        )
        .select_related("book")
        .order_by("-issue_date")
    )

    total_books = issues.count()

    active_books = 0
    book_types = []
    recent_books = []

    for issue in issues:

        if issue.return_date is None:
            active_books += 1

        if issue.book and issue.book.type:
            book_types.append(
                issue.book.type
            )

        if (
            issue.book and
            len(recent_books) < 3
        ):
            recent_books.append(
                issue.book.title
            )

    favorite_type = None

    if book_types:
        favorite_type = (
            Counter(book_types)
            .most_common(1)[0][0]
        )

    return {

        "is_reader":
            total_books > 0,

        "total_books":
            total_books,

        "active_books":
            active_books,

        "favorite_type":
            favorite_type,

        "recent_books":
            recent_books,

        "suggestion":
            None if total_books > 0
            else (
                "Encourage regular reading and library participation "
                "to support learning beyond the classroom."
            )
    }

# 16 Retrieves student project information
def get_project_data(student, school):

    projects = (
        Project.objects
        .filter(
            student=student,
            school=school
        )
        .order_by("-date")
    )

    return {
        "has_projects": projects.exists(),
        "project_count": projects.count(),
        "projects": [
            {
                "title": project.title,
                "description": project.description,
                "type": project.type,
                "date": (
                    project.date.strftime("%d %b %Y")
                    if project.date else ""
                )
            }
            for project in projects
        ]
    }

# 17 Identifies academic strengths, weaknesses and attention areas

def get_academic_summary(
    subject_wise_marks,
    remedial_data
):

    def get_subject_status(score):

        if score >= 85:
            return "Excellent"
        if score >= 70:
            return "Strong"
        if score >= 60:
            return "Good"
        if score >= 50:
            return "Needs Attention"

        return "Critical"

    if not subject_wise_marks:

        return {
            "top_subject": None,
            "weak_subject": None,
            "attention_area": None,
            "top_3_subjects": [],
            "bottom_3_subjects": [],
            "remedial_status": False,
            "remedial_subject": None,
            "remedial_sessions": 0
        }

    sorted_subjects = sorted(
        subject_wise_marks,
        key=lambda x: x["percentage"],
        reverse=True
    )

    top_subject = sorted_subjects[0]
    weak_subject = sorted_subjects[-1]

    top_3_subjects = [
        {
            "subject": subject["subject_name"],
            "percentage": subject["percentage"],
            "status": get_subject_status(
                subject["percentage"]
            )
        }
        for subject in sorted_subjects[:3]
    ]

    bottom_3_subjects = [
        {
            "subject": subject["subject_name"],
            "percentage": subject["percentage"],
            "status": get_subject_status(
                subject["percentage"]
            )
        }
        for subject in reversed(
            sorted_subjects[-3:]
        )
    ]

    attention_area = (
        weak_subject["subject_name"]
        if weak_subject["percentage"] < 60
        else None
    )

    return {
        "top_subject": {
            "name": top_subject["subject_name"],
            "percentage": top_subject["percentage"]
        },
        "weak_subject": {
            "name": weak_subject["subject_name"],
            "percentage": weak_subject["percentage"]
        },
        "top_3_subjects": top_3_subjects,
        "bottom_3_subjects": bottom_3_subjects,
        "attention_area": attention_area,
        "remedial_status": remedial_data["is_remedial"],
        "remedial_subject": remedial_data["primary_remedial_subject"],
        "remedial_sessions": remedial_data["primary_remedial_sessions"]
    }

# 18 Retrieves multi-year student performance data

def get_student_five_year_data(
    student,
    selected_year_id
):

    if not student:
        return []

    current_year = AcademicYear.objects.filter(
        id=selected_year_id
    ).first()

    if not current_year:
        return []

    years = (
        AcademicYear.objects
        .filter(
            start_date__lte=current_year.start_date
        )
        .order_by("-start_date")[:5]
    )

    student_ids = (
        Student.objects
        .filter(
            parent=student.parent,
            school=student.school,
            first_name=student.first_name,
            last_name=student.last_name
        )
        .values_list(
            "id",
            flat=True
        )
    )

    enrollments = (
        StudentEnrollment.objects
        .filter(
            student_id__in=student_ids,
            academic_year__in=years,
            school=student.school
        )
        .select_related(
            "academic_year"
        )
        .order_by(
            "academic_year__start_date"
        )
    )

    result = []

    for enrollment in enrollments:

        marks = (
            Mark.objects
            .filter(
                student_enrollment=enrollment
            )
            .select_related(
                "exam_subject__subject__subject_master"
            )
        )

        subjects = {}

        for mark in marks:

            subject_name = (
                mark.exam_subject
                .subject
                .subject_master
                .name
            )

            if subject_name not in subjects:

                subjects[subject_name] = {
                    "obtained": 0,
                    "total": 0
                }

            subjects[subject_name]["obtained"] += float(
                mark.obtained_marks or 0
            )

            subjects[subject_name]["total"] += float(
                mark.total_marks or 0
            )

        subject_scores = []

        for subject_name, values in subjects.items():

            percentage = 0

            if values["total"] > 0:

                percentage = round(
                    (
                        values["obtained"]
                        / values["total"]
                    ) * 100,
                    2
                )

            subject_scores.append({
                "subject": subject_name,
                "percentage": percentage
            })

        result.append({
            "academic_year":
                enrollment.academic_year.name,

            "student_id":
                enrollment.student_id,

            "enrollment_id":
                enrollment.id,

            "subjects":
                subject_scores
        })

    return result

# 19 Prepares data for a subject-performance heatmap

def get_subject_heatmap_data(five_year_data):

    years = []
    subjects = set()
    values = []

    for year_index, year in enumerate(five_year_data):

        years.append(year["academic_year"])

        for subject_data in year["subjects"]:

            subjects.add(
                subject_data["subject"]
            )

    subjects = sorted(list(subjects))

    for year_index, year in enumerate(five_year_data):

        for subject_data in year["subjects"]:

            values.append({
                "x": year["academic_year"],
                "y": subject_data["subject"],
                "v": subject_data["percentage"]
            })

    return {
        "years": years,
        "subjects": subjects,
        "values": values
    }

# 20 Calculates subject performance trends across academic years

def get_subject_growth_journey(student, selected_year_id):

    result = {
        "subjects": [],
        "top_performer": None,
        "top_improving_subject": None,
        "top_declining_subject": None,
        "most_consistent_subject": None,
        "best_retained_subject": None,
        "weak_subject": None,
        "improved_subject_count": 0,
        "stable_subject_count": 0,
        "declining_subject_count": 0,
        "growth_summary": ""
    }

    five_year_data = get_student_five_year_data(
        student,
        selected_year_id,

    )

    if not five_year_data:
        return result

    subject_history = {}

    for year_data in five_year_data:
        for subject in year_data["subjects"]:

            subject_name = subject["subject"]

            if subject_name not in subject_history:
                subject_history[subject_name] = []

            subject_history[subject_name].append(
                subject["percentage"]
            )

    for subject_name, scores in subject_history.items():

        current_score = scores[-1]
        first_score = scores[0]

        growth = round(
            current_score - first_score,
            2
        )

        score_range = round(
            max(scores) - min(scores),
            2
        )

        years_present = len(scores)

        if growth >= 5:
            trend = "Strong Growth"
        elif growth > 0:
            trend = "Improving"
        elif growth >= -5:
            trend = "Stable"
        else:
            trend = "Declining"

        if current_score >= 85:
            performance_band = "Excellent"
        elif current_score >= 70:
            performance_band = "Strong"
        elif current_score >= 60:
            performance_band = "Good"
        else:
            performance_band = "Needs Attention"

        result["subjects"].append({
            "subject": subject_name,
            "current_score": current_score,
            "first_score": first_score,
            "five_year_growth": growth,
            "history": scores,
            "years_present": years_present,
            "score_range": score_range,
            "trend": trend,
            "performance_band": performance_band
        })

    if not result["subjects"]:
        return result

    result["top_performer"] = max(
        result["subjects"],
        key=lambda x: x["current_score"]
    )

    result["weak_subject"] = min(
        result["subjects"],
        key=lambda x: x["current_score"]
    )

    result["most_consistent_subject"] = min(
        result["subjects"],
        key=lambda x: x["score_range"]
    )

    positive_subjects = [
        s for s in result["subjects"]
        if s["five_year_growth"] > 0
    ]

    declining_subjects = [
        s for s in result["subjects"]
        if s["five_year_growth"] < -5
    ]

    stable_subjects = [
        s for s in result["subjects"]
        if -5 <= s["five_year_growth"] <= 5
    ]

    result["improved_subject_count"] = len(positive_subjects)
    result["stable_subject_count"] = len(stable_subjects)
    result["declining_subject_count"] = len(declining_subjects)

    if declining_subjects:
        result["top_declining_subject"] = min(
            declining_subjects,
            key=lambda x: x["five_year_growth"]
        )

    if positive_subjects:

        result["top_improving_subject"] = max(
            positive_subjects,
            key=lambda x: x["five_year_growth"]
        )

        result["best_retained_subject"] = result[
            "most_consistent_subject"
        ]

        result["growth_summary"] = (
            f"{result['top_improving_subject']['subject']} "
            f"shows the strongest long-term improvement with a "
            f"growth of {result['top_improving_subject']['five_year_growth']} "
            f"percentage points. "
            f"{result['top_performer']['subject']} remains the "
            f"highest performing subject currently."
        )

    else:

        result["top_improving_subject"] = result[
            "top_performer"
        ]

        result["best_retained_subject"] = result[
            "most_consistent_subject"
        ]

        result["growth_summary"] = (
            f"No subject has shown overall positive growth across "
            f"the selected academic period. "
            f"{result['top_performer']['subject']} remains the "
            f"strongest performing subject with "
            f"{result['top_performer']['current_score']}%. "
            f"{result['most_consistent_subject']['subject']} has "
            f"shown the most stable performance over the years."
        )

    return result

# 21 Combines learning-related information to identify strengths and concerns

def get_learning_rhythm(library_data, subject_growth_journey, remedial_data, project_data):

    strengths = []
    concerns = []

    if library_data["is_reader"]:

        strengths.append({
            "type": "reading",
            "books_read": library_data["total_books"],
            "favorite_type": library_data["favorite_type"]
        })

    top_growth = (
        subject_growth_journey.get(
            "top_improving_subject"
        )
    )

    if top_growth:

        strengths.append({
            "type": "academic_growth",
            "subject": top_growth["subject"],
            "growth": top_growth["five_year_growth"]
        })

    if project_data["project_count"] > 0:

        strengths.append({
            "type": "projects",
            "count": project_data["project_count"]
        })

    weak_subject = (
        subject_growth_journey.get(
            "weak_subject"
        )
    )

    if weak_subject:

        concerns.append({
            "type": "weak_subject",
            "subject": weak_subject["subject"],
            "score": weak_subject["current_score"]
        })

    declining_subject = (
        subject_growth_journey.get(
            "top_declining_subject"
        )
    )

    if declining_subject:

        concerns.append({
            "type": "declining_subject",
            "subject": declining_subject["subject"],
            "decline": abs(
                declining_subject["five_year_growth"]
            )
        })

    if remedial_data["is_remedial"]:

        concerns.append({
            "type": "remedial",
            "subject": remedial_data[
                "primary_remedial_subject"
            ],
            "sessions": remedial_data[
                "primary_remedial_sessions"
            ]
        })

    return {

        "reading_profile": {
            "is_reader":
                library_data["is_reader"],

            "books_read":
                library_data["total_books"],

            "active_books":
                library_data["active_books"],

            "favorite_type":
                library_data["favorite_type"]
        },

        "project_engagement": {
            "project_count":
                project_data["project_count"],

            "has_projects":
                project_data["has_projects"]
        },

        "strengths":
            strengths,

        "concerns":
            concerns
    }


@require_POST
def parent_dashboard_chat(request, student_id, year_id):
    user = get_logged_in_user(request)
    parent = get_parent(user)
    if not parent:
        return JsonResponse({"error": "Sign in as a parent to use the assistant."}, status=403)

    student = get_children(parent, user.school).filter(pk=student_id).first()
    enrollment = get_enrollment(student, year_id, user.school)
    if not enrollment:
        return JsonResponse({"error": "The selected student or year is unavailable."}, status=404)

    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeError):
        return JsonResponse({"error": "Enter a valid question."}, status=400)

    question = payload.get("question") if isinstance(payload, dict) else None
    if not isinstance(question, str) or not question.strip() or len(question) > 1000:
        return JsonResponse({"error": "Enter a question of up to 1,000 characters."}, status=400)

    history = payload.get("history", [])
    if not isinstance(history, list) or len(history) > 4 or any(
        not isinstance(turn, dict)
        or not isinstance(turn.get("question"), str)
        or len(turn["question"]) > 1000
        or not isinstance(turn.get("reply"), str)
        or len(turn["reply"]) > 5000
        for turn in history
    ):
        return JsonResponse({"error": "The conversation could not be read."}, status=400)
    history = [{"question": turn["question"], "reply": turn["reply"]} for turn in history]

    summary = get_student_year_summary(enrollment)
    dashboard_data = {
        "academic_year": enrollment.academic_year.name,
        "class": enrollment.division.class_ref.name,
        "overall_score_percent": summary.avg_marks if summary else None,
        "attendance_percent": summary.attendance_percentage if summary else None,
        "subjects": get_subject_wise_marks(enrollment),
        "growth_over_time": get_subject_growth_journey(student, year_id),
        "library_all_years": get_library_data(student, user.school),
        "recent_achievements_all_years": get_achievements(student, user.school)[:10],
        "projects_all_years": get_project_data(student, user.school),
        "learning_support": get_remedial_data(enrollment),
    }
    try:
        reply = answer_dashboard_question(question.strip(), history, dashboard_data)
    except Exception:
        logger.exception("Parent dashboard chat request failed")
        return JsonResponse(
            {"error": "The assistant is unavailable right now. Please try again."},
            status=503
    )


def parent_dashboard(request):

    user = get_logged_in_user(
        request
    )

    if not user:
        return redirect("/")

    parent = get_parent(user)

    if not parent:

        return render(
            request,
            "parent/dashboard.html",
            {
                "error":
                "Parent not found"
            }
        )

    children = list(get_children(parent, user.school))

    if not children:

        return render(
            request,
            "parent/dashboard.html",
            {
                "error":
                "No students found"
            }
        )

    unique_children = get_unique_children(
        children
    )

    selected_child_name = (
        get_selected_child_name(
            request,
            unique_children
        )
    )

    academic_years = (
        get_academic_years()
    )

    selected_year_id = (
        get_selected_academic_year(
            request
        )
    )

    child = get_student_for_year(
        parent,
        user.school,
        selected_child_name,
        selected_year_id
    )

    data = dashboard_data(
        "parent-v2",
        f"{user.school_id}:{user.id}:{child.pk if child else 'none'}:{selected_year_id}",
        lambda: _build_parent_data(child, selected_year_id, user.school),
    )
    career_guidance, pending_key = get_background_career_guidance(data["career_context"])
    guidance_url = ""
    if pending_key:
        token = signing.dumps([user.id, user.school_id, pending_key], salt="parent-guidance")
        guidance_url = reverse("parent_guidance", args=[token])

    return render(request, "parent/dashboard.html", {
        **data,
        "learning_insights": child_chart_insights(child, data),
        "child_exam_insights": child_exam_insights(child, data, user.school_id, selected_year_id),
        "child_attendance_insight": child_attendance_insight(child, data, user.school_id, selected_year_id),
        "child": child,
        "parent": parent,
        "children": unique_children,
        "academic_years": academic_years,
        "selected_child_name": selected_child_name,
        "selected_year_id": int(selected_year_id) if selected_year_id else None,
        "career_guidance": career_guidance,
        "guidance_url": guidance_url,
        "father_name": parent.father_name,
        "mother_name": parent.mother_name,
        "guardian": "",
        "phone": ", ".join(filter(None, [parent.father_phone, parent.mother_phone])),
    })


def child_chart_insights(child, data):
    if not child or getattr(data.get("enrollment"), "student_id", None) != child.pk:
        return {}
    subject = data.get("subject_performance_analytics", {})
    notes = {"subject": recorded(
        "parent.graph.subject_chart", "child_subject_mark_average", "Displayed subject scores",
        range_points(zip(subject.get("labels", ()), subject.get("scores", ()))),
        detail="Lowest and highest recorded subject scores for this child in the selected year.",
        outcome="Different subjects may use different assessments.",
    )}
    history = data.get("five_year_data") or ()
    if len(history) < 2 or len({row["academic_year"] for row in history}) != len(history) or any(
        row.get("student_id") != child.pk for row in history
    ):
        return notes
    growth = data.get("subject_growth_journey", {}).get("subjects", ())
    candidates = []
    for item in growth:
        observations = [
            (row["academic_year"], subject["percentage"])
            for row in history for subject in row["subjects"]
            if subject["subject"] == item["subject"] and percentage(subject["percentage"])
        ]
        if len(observations) > 1 and (observations[0][1], observations[-1][1]) == (item["first_score"], item["current_score"]):
            candidates.append((abs(item["current_score"] - item["first_score"]), item["subject"], observations))
    if candidates:
        _, name, observations = max(candidates)
        notes["growth"] = recorded(
            "parent.graph.growth_chart", "child_subject_growth", f"{name} across recorded years",
            [observations[0], observations[-1]],
            detail="Largest recorded subject change for this child among the verified start and end scores shown.",
            outcome="The scores describe this child's records. Assessments may differ across years.",
        )
    return notes


def child_exam_insights(child, data, school_id, year_id):
    if not child or not year_id or getattr(data.get("enrollment"), "student_id", None) != child.pk:
        return []
    subjects = data.get("subject_wise_marks", ())
    if not any(len(subject["exams"]) >= 2 for subject in subjects):
        return []
    calendar = dashboard_data("parent-exam-calendar", f"{school_id}:{year_id}", lambda: list(
        Exam.objects.filter(school_id=school_id, academic_year_id=year_id)
        .values_list("name", "start_date", "exam_type_id")
    ))
    occurrences = Counter(name for name, _, _ in calendar)
    dates = {name: (day, kind) for name, day, kind in calendar if occurrences[name] == 1}
    notes = []
    for subject_index, subject in enumerate(subjects):
        exams = sorted(((dates[exam["exam_name"]], index, exam) for index, exam in enumerate(subject["exams"])
                        if exam["exam_name"] in dates and exam["exam_total_marks"] > 0),
                       key=lambda item: item[0][0])
        for (day, kind), index, exam in exams:
            structure = Counter((part["exam_type"], part["total"]) for part in exam["exam_types"])
            if not structure or any(total <= 0 for _, total in structure):
                continue
            earlier = [(d, item) for (d, k), _, item in exams if d < day and k == kind
                       and Counter((part["exam_type"], part["total"]) for part in item["exam_types"]) == structure]
            if not earlier:
                continue
            latest = max(d for d, _ in earlier)
            matches = [item for d, item in earlier if d == latest]
            if len(matches) != 1:
                continue
            previous = matches[0]
            note = recorded(
                "parent.subject.exam_card", "child_comparable_exam_score", f"{subject['subject_name']} examination scores",
                [(previous["exam_name"], previous["exam_percentage"]), (exam["exam_name"], exam["exam_percentage"])],
                detail="Uses the previous examination for this child with the same subject, examination type and mark structure.",
                outcome="These are the child's recorded scores.",
            )
            if note:
                notes.append((f"parent-exam-{subject_index}-{index}", note))
    return notes


def child_attendance_insight(child, data, school_id, year_id):
    if not child or not year_id or getattr(data.get("enrollment"), "student_id", None) != child.pk or not data.get("summary"):
        return None
    years, _ = principal_dataset.academic_years(school_id)
    history = History(school_id, years, year_id)
    if not history:
        return None
    shown = data["days_present"]

    def build():
        earlier, current = [
            attendance_summary(principal_dataset.historical_attendance_days(y.id, school_id, y.start_date, end, [child.pk]))
            for y, end in ((history.previous, history.ends[1]), (history.current, history.ends[0]))
        ]
        if not earlier[3] or not percentage(shown):
            return None
        if not current[3] or round(current[1], 2) != round(float(shown), 2):
            return insufficient(
                "parent.profile.attendance", "child_recorded_attendance_rate", "Attendance across academic years",
                "Earlier attendance records exist, but the recorded student-days do not verify the displayed attendance for the same period.",
            )
        return recorded(
            "parent.profile.attendance", "child_recorded_attendance_rate", "Attendance across academic years",
            history.count_points(earlier[1], current[1]),
            detail=f"Equal elapsed periods: {count_with_share(earlier[2], earlier[3])} of {earlier[3]} recorded days present earlier, "
                   f"and {count_with_share(current[2], current[3])} of {current[3]} present now.",
            outcome="Uses recorded days for this child only.",
        )

    return dashboard_data("parent-attendance-insight",
                          f"{school_id}:{child.pk}:{year_id}:{history.previous.id}:{history.ends}:{shown}", build)


@never_cache
@require_GET
def parent_guidance(request, token):
    user = get_logged_in_user(request)
    if not user:
        return HttpResponse(status=403)

    try:
        user_id, school_id, key = signing.loads(token, salt="parent-guidance", max_age=300)
    except signing.BadSignature:
        return HttpResponse(status=404)

    if (user.id, user.school_id) != (user_id, school_id):
        return HttpResponse(status=404)

    guidance, pending = read_background_career_guidance(key)
    if guidance is None:
        return HttpResponse(status=202 if pending else 204)
    return render(request, "parent/career_guidance.html", {"career_guidance": guidance})


def _build_parent_data(child, selected_year_id, school):
    enrollment = get_enrollment(
        child,
        selected_year_id,
        school
    )

    summary = get_student_year_summary(
        enrollment
    )

    attendance_data = {
        "days_present": summary.attendance_percentage if summary else 0,
    }

    behaviour_data = None

    subject_wise_marks = get_subject_wise_marks(
        enrollment
    )

    subject_wise_marks_json = json.dumps(
        subject_wise_marks
    )

    subject_performance_analytics = (
        get_subject_performance_analytics(
            subject_wise_marks
        )
    )

    subject_performance_analytics_json = json.dumps(
        subject_performance_analytics
    )

    subject_growth_analytics = (
        get_subject_growth_analytics(
            subject_wise_marks
        )
    )

    subject_growth_analytics_json = json.dumps(
        subject_growth_analytics
    )


    achievements = get_achievements(child, school, academic_year_id=selected_year_id) if child and selected_year_id else []

    library_data = get_library_data(
        child,
        school
    )

    library_data_json = json.dumps(
        library_data
    )


    remedial_data = get_remedial_data(
        enrollment
    )

    remedial_data_json = json.dumps(
        remedial_data
    )

    project_data = get_project_data(
        child,
        school
    )

    project_data_json = json.dumps(
        project_data
    )

    academic_summary = (
        get_academic_summary(
            subject_wise_marks,
            remedial_data
        )
    )

    academic_summary_json = json.dumps(
        academic_summary
    )


    subject_growth_journey = (
        get_subject_growth_journey(
            child,
            selected_year_id
        )
    )

    subject_growth_journey_json = json.dumps(
        subject_growth_journey
    )


    learning_rhythm = (
        get_learning_rhythm(
            library_data,
            subject_growth_journey,
            remedial_data,
            project_data
        )
    )

    learning_rhythm_json = json.dumps(
        learning_rhythm
    )




    five_year_data = get_student_five_year_data(
        child,
        selected_year_id
    )

    five_year_data_json = json.dumps(
        five_year_data
    )

    subject_heatmap = (
        get_subject_heatmap_data(
            five_year_data
        )
    )

    subject_heatmap_json = json.dumps(
        subject_heatmap
    )



    career_context = build_career_context(
        child={
            "first_name": getattr(child, "first_name", ""),
            "last_name": getattr(child, "last_name", ""),
        },
        summary={
            "std": enrollment.division.class_ref.name if enrollment else "",
            "division": enrollment.division.name if enrollment else "",
            "overall_score": summary.avg_marks if summary else 0,
        },
        academic_summary=academic_summary,
        subject_growth_journey=subject_growth_journey,
        learning_rhythm=learning_rhythm,
        library_data=library_data,
        project_data=project_data,
        achievements=achievements,
        remedial_data=remedial_data,
        attendance_data=attendance_data,
        behaviour_data=behaviour_data,
    )

    return {
        "enrollment": enrollment,
        "summary": summary,
        "subject_wise_marks": subject_wise_marks,
        "subject_wise_marks_json": subject_wise_marks_json,
        "subject_performance_analytics": subject_performance_analytics,
        "subject_performance_analytics_json": subject_performance_analytics_json,
        "subject_growth_analytics": subject_growth_analytics,
        "subject_growth_analytics_json": subject_growth_analytics_json,
        "achievements": achievements,
        "library_data": library_data,
        "library_data_json": library_data_json,
        "remedial_data": remedial_data,
        "remedial_data_json": remedial_data_json,
        "project_data": project_data,
        "project_data_json": project_data_json,
        "career_context": career_context,
        "academic_summary": academic_summary,
        "academic_summary_json": academic_summary_json,
        "subject_growth_journey": subject_growth_journey,
        "subject_growth_journey_json": subject_growth_journey_json,
        "learning_rhythm": learning_rhythm,
        "learning_rhythm_json": learning_rhythm_json,
        "five_year_data": five_year_data,
        "five_year_data_json": five_year_data_json,
        "subject_heatmap": subject_heatmap,
        "subject_heatmap_json": subject_heatmap_json,
        "std": enrollment.division.class_ref.name if enrollment else "",
        "division": enrollment.division.name if enrollment else "",
        "roll_number": enrollment.roll_number if enrollment else "",
        "overall_score": summary.avg_marks if summary else 0,
        "days_present": summary.attendance_percentage if summary else 0,
    }
