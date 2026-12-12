"""Explicit destinations for observations taken from existing dashboard components."""
from django.conf import settings

from app.statistical_engine import Comparison, interpretations, percentage

# Source IDs include the unit and comparison context where it affects meaning.
COMPONENT_METRICS = {
    "principal.school.class_marks": "class_mark_average",
    "principal.school.exam_marks": "exam_mark_average",
    "principal.school.attendance": "monthly_attendance_rate",
    "principal.school.support_marks": "below_pass_class_average",
    "principal.school.pass_chart": "overall_student_pass_share",
    "principal.school.enrolment_kpi": "school_enrolment_count",
    "principal.school.pass_kpi": "overall_student_pass_rate",
    "principal.school.below_pass_kpi": "overall_student_below_pass_rate",
    "principal.school.achievement_kpi": "school_achievement_record_count",
    "principal.school.achievement_chart": "achievement_record_count_by_category",
    "principal.achievements.category_chart": "achieving_student_count_by_category",
    "principal.achievements.division_chart": "achievement_record_count_by_division",
    "principal.achievements.total_kpi": "class_achievement_record_count",
    "principal.support.subject_chart": "below_pass_case_count_by_subject",
    "principal.support.student_kpi": "students_flagged_for_support",
    "principal.subject.class_marks": "subject_mark_average",
    "principal.division.chart": "division_mark_average",
    "principal.division.table": "division_mark_average",
    "principal.division.rank_history": "comparable_division_rank",
    "principal.division.below_pass_kpi": "ranked_students_below_pass_rate",
    "principal.division.leading_kpi": "comparable_division_rank",
    "principal.exam.average_kpi": "exam_mark_average",
    "principal.exam.pass_kpi": "exam_mark_pass_rate",
    "principal.exam.chart": "exam_mark_average",
    "principal.exam.table": "exam_mark_row_count",
    "principal.student.subject_chart": "subject_mark_average",
    "teacher.analysis.division_chart": "same_subject_division_mark_average",
    "teacher.profile.division_chart": "same_exam_subject_division_average",
    "teacher.profile.attendance": "teacher_recorded_attendance_rate",
    "teacher.profile.homework": "teacher_homework_assignment_count",
    "parent.graph.subject_chart": "child_subject_mark_average",
    "parent.graph.growth_chart": "child_subject_growth",
    "parent.subject.exam_card": "child_comparable_exam_score",
    "parent.profile.attendance": "child_recorded_attendance_rate",
    "superadmin.school.average_chart": "same_year_school_mark_average",
    "superadmin.school.history_chart": "school_historical_mark_average",
    "superadmin.school.enrolment_kpi": "authorized_school_enrolment_count",
    "superadmin.achievement.category_chart": "achievement_record_count_by_category",
}


def valid_comparison(comparison):
    values = comparison.previous, comparison.current
    if comparison.unit == "count":
        return comparison.descriptive and all(type(v) is int and v >= 0 for v in values)
    if comparison.unit == "rank":
        return comparison.descriptive and all(type(v) is int and v > 0 for v in values)
    return all(percentage(v) for v in values)


def bind(component, metric, comparison):
    """Render only observations with the exact unit permitted by the destination."""
    if COMPONENT_METRICS.get(component) != metric:
        return None
    if not valid_comparison(comparison):
        return None
    return bind_family([(component, metric, comparison)])[component]


def bind_family(bindings):
    valid = [(component, metric, comparison) for component, metric, comparison in bindings
             if COMPONENT_METRICS.get(component) == metric and valid_comparison(comparison)]
    notes = interpretations([comparison for _, _, comparison in valid], settings.STATISTICAL_ALPHA)
    return {
        component: {**note, "component": component, "metric": metric,
                    "comparison_type": "recorded" if comparison.descriptive else "paired"}
        for (component, metric, comparison), note in zip(valid, notes)
    }


def reuse(component, note):
    if note and COMPONENT_METRICS.get(component) == note["metric"]:
        return {**note, "component": component}


def insufficient(component, metric, title, reason):
    if COMPONENT_METRICS.get(component) != metric:
        return None
    return {"title": title, "status": "Insufficient data", "text": reason,
            "component": component, "metric": metric, "comparison_type": "unavailable"}


def recorded(component, metric, title, points, *, detail, outcome=None):
    """Summarize the first and last usable values already produced by a component."""
    values = [(label, value) for label, value in points if label and percentage(value)]
    if len(values) < 2:
        return None
    label_a, value_a = values[0]
    label_b, value_b = values[-1]
    if label_a == label_b:
        return None
    return bind(component, metric, Comparison(
        title, str(label_a), str(label_b), value_a, value_b, descriptive=True,
        detail=detail, outcome=outcome or "This comparison describes the recorded values shown here.",
    ))


def chart_points(card, series=0):
    data = card["cfg"]["data"]
    return zip(data["labels"], data["datasets"][series]["data"])


def recorded_counts(component, metric, title, points, *, detail, outcome=None):
    values = [(label, count) for label, count in points if label and type(count) is int and count >= 0]
    if len(values) < 2 or values[0][0] == values[-1][0]:
        return None
    (a, first), (b, last) = values[0], values[-1]
    return bind(component, metric, Comparison(
        title, str(a), str(b), first, last, descriptive=True, detail=detail, unit="count",
        outcome=outcome or "These are recorded counts. The groups may differ in size or opportunity.",
    ))


def division_points(card):
    """Find the widest observed same-subject gap among the displayed bars."""
    data = card["cfg"]["data"]
    candidates = []
    for index, subject in enumerate(data["labels"]):
        points = [(series["label"], series["data"][index]) for series in data["datasets"]
                  if percentage(series["data"][index])]
        if len(points) >= 2:
            low, high = range_points(points)
            candidates.append((high[1] - low[1], subject, (low, high)))
    if not candidates:
        return "", ()
    _, subject, points = max(candidates, key=lambda item: (item[0], item[1].casefold()))
    return subject, points


def range_points(points):
    values = sorted(((label, value) for label, value in points if label and percentage(value)),
                    key=lambda point: (point[1], str(point[0]).casefold()))
    return (values[0], values[-1]) if len(values) >= 2 else ()


def largest_change(before, current):
    """Select the largest observed change for an explicitly matched series."""
    shared = [(name, before[name], current[name]) for name in before.keys() & current.keys()
              if before[name] != current[name]]
    return max(shared, key=lambda item: (abs(item[2] - item[1]), str(item[0]).casefold()), default=None)
