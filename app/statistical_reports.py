"""School-scoped metric definitions.

Examinations and pass rates use one score per student across shared subjects.
Academic-year comparisons align exam series and subjects within recurring
division tracks. The pass denominator is the evaluated student cohort.

Attendance uses unambiguous recorded student-days in aligned year windows.
Remedial follow-up uses matching subject results before and after recorded
sessions. Shared school-wide changes and differences between assessments may
influence comparisons across divisions.

Achievement reach uses unique award recipients over enrolled students and
describes recorded events. Activity eligibility and recording completeness
are unavailable. Fixed-division rankings and cross-subject averages also
remain descriptive. Related outcomes share a correction family.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import re
from statistics import mean
from itertools import combinations

from django.conf import settings
from django.utils.timezone import localdate

from app.dashboard_cache import dashboard_data
from app.models import RemedialSession
from app.statistical_engine import Comparison, interpretations, percentage, theil_sen_change
from app.views.principal import dataset as ds


@dataclass(frozen=True)
class Scope:
    cls: str = ""
    division: str = ""
    stream: str = ""
    grades: tuple = ()
    student: int | None = None
    exam: int | None = None
    subject: str = ""
    subject_type: str = ""
    category: str = ""


@dataclass(frozen=True)
class ReportAccess:
    role: str
    account: int
    # None means school-wide access. An empty tuple grants no teaching data.
    assignments: tuple | None = None
    student: int | None = None

    def __post_init__(self):
        if self.role == "parent" and self.student is None:
            raise ValueError("Parent reports require one linked student.")
        if self.role == "teacher" and self.assignments is None:
            raise ValueError("Teacher reports require explicit assignment grants.")


def restrict_data(data, year_id, access):
    if access.student is not None:
        students = {sid: row for sid, row in data["students"].items() if sid == access.student}
        records = [row for row in data["records"] if row["student_id"] in students]
    elif access.assignments is not None:
        allowed = {(division_id, assignment_id) for year, division_id, assignment_id in access.assignments
                   if str(year) == str(year_id)}
        divisions = {division_id for division_id, _ in allowed}
        students = {sid: row for sid, row in data["students"].items() if row["division_id"] in divisions}
        records = [row for row in data["records"] if row["student_id"] in students and
                   (students[row["student_id"]]["division_id"], row.get("subject_assignment_id")) in allowed]
    else:
        return data
    exams = {row["exam_id"] for row in records}
    filtered = {
        "students": students, "records": records,
        "exams": {eid: exam for eid, exam in data["exams"].items() if eid in exams},
    }
    if "attendance_daily_by_student" in data:
        filtered["attendance_daily_by_student"] = {
            sid: rows for sid, rows in data["attendance_daily_by_student"].items() if sid in students
        }
    return filtered


REPORT_METRICS = {
    "School Analysis": ("historical", "class_history", "pass_rate", "exam", "trend", "attendance", "achievements", "remedial"),
    "Student Analysis": ("exam", "historical", "attendance"),
    "Subject Strength": ("subjects", "subject_history"),
    "Division Ranking": ("divisions", "division_history"),
    "Examination Analysis": ("exam", "exam_pass", "division_history", "historical", "trend"),
    "Remedial Support": ("remedial",),
    "Student Achievements": ("achievements",),
}


def selected_students(data, scope):
    return {
        s["id"]: s for s in ds.students_in(data, scope.cls, scope.division, scope.stream, scope.grades)
        if not s.get("ambiguous_enrollment") and (scope.student is None or s["id"] == scope.student)
    }


def division(student):
    """A grade/stream/section track can recur with a different class cohort."""
    return (
        str(student["class"]).casefold(),
        (student.get("stream") or student.get("class_stream") or "").casefold(),
        (student.get("raw_division") or student["division"]).strip().casefold(),
    )


def valid_marks(data, students, scope):
    indexed, conflicts = {}, set()
    for row in data["records"]:
        sid, eid, value = row["student_id"], row["exam_id"], row["pct"]
        if sid not in students or (scope.subject and row["subject"] != scope.subject):
            continue
        if scope.subject_type and row["type"] != scope.subject_type:
            continue
        subject = row.get("subject_master_id")
        if not subject:
            continue
        key = (eid, sid, subject)
        if (not row.get("valid_for_statistics") or not percentage(value)
                or (key in indexed and indexed[key] != value)):
            conflicts.add(key)
        else:
            indexed[key] = value
    exams = defaultdict(lambda: defaultdict(dict))
    for (eid, sid, subject), value in indexed.items():
        if (eid, sid, subject) not in conflicts:
            exams[eid][sid][subject] = value
    return exams


def exam_order(data, marks):
    return sorted(
        (e for e in data["exams"].values() if e.get("start") and e["id"] in marks),
        key=lambda e: (e["start"], e["id"]),
    )


def paired_students(before, after):
    previous, current = {}, {}
    for sid in before.keys() & after.keys():
        common = before[sid].keys() & after[sid].keys()
        if common:
            previous[sid] = mean(before[sid][subject] for subject in common)
            current[sid] = mean(after[sid][subject] for subject in common)
    return previous, current


def rates(previous, current, threshold):
    return tuple({sid: 100.0 * (value >= threshold) for sid, value in cohort.items()}
                 for cohort in (previous, current))


def groups(values, students):
    result = defaultdict(list)
    for sid, value in values.items():
        group = division(students[sid])
        if group[-1]:
            result[group].append(value)
    return result


def compare(title, labels, previous, current, old_students, students, *, detail="", paired=False,
            outcome="", descriptive=False, totals=None):
    if paired and previous.keys() != current.keys():
        raise ValueError("Paired measurements must use the same students.")
    old_groups, new_groups = groups(previous, old_students), groups(current, students)
    tracks = old_groups.keys() & new_groups.keys()
    # A student moving between observed tracks links their outcomes across units.
    for sid in previous.keys() & current.keys():
        old_track, new_track = division(old_students[sid]), division(students[sid])
        if old_track != new_track:
            tracks.discard(old_track)
            tracks.discard(new_track)
    pairs = tuple(
        (mean(old_groups[g]), mean(new_groups[g])) for g in sorted(tracks)
        if paired and len(old_groups[g]) >= 3 and len(new_groups[g]) >= 3
    )
    values = totals if totals is not None else (
        mean(previous.values()) if previous else None, mean(current.values()) if current else None,
    )
    return Comparison(title, *labels, *values, pairs, detail, descriptive or (not paired and bool(previous and current)), outcome)


def exam_comparison(data, marks, scope):
    ordered = exam_order(data, marks)
    if not ordered:
        return {}, {}, ("", "")
    current = next((e for e in ordered if e["id"] == scope.exam), None) if scope.exam else ordered[-1]
    if current is None:
        return {}, {}, ("", "")
    kind = current.get("exam_type_id")
    earlier = [e for e in ordered if kind is not None and e.get("exam_type_id") == kind and e["start"] < current["start"]]
    before, after = {}, {}
    previous_label = ""
    # Skip disjoint assessments, such as different grade-specific exam series.
    for previous in reversed(earlier):
        before, after = paired_students(marks[previous["id"]], marks[current["id"]])
        if before:
            previous_label = previous["name"]
            break
    return before, after, (previous_label, current["name"])


def exam_trend(data, marks, students, scope):
    title = "Progress across four examinations"
    ordered = exam_order(data, marks)
    end = next((e for e in ordered if e["id"] == scope.exam), None) if scope.exam else (ordered[-1] if ordered else None)
    if end is None or end.get("exam_type_id") is None:
        return Comparison(title)
    series = [end]
    common = {sid: set(values) for sid, values in marks[end["id"]].items()}
    for candidate in reversed(ordered):
        if candidate["start"] >= series[-1]["start"] or candidate.get("exam_type_id") != end["exam_type_id"]:
            continue
        rows = marks[candidate["id"]]
        overlap = {sid: common[sid] & rows[sid].keys() for sid in common.keys() & rows.keys()}
        overlap = {sid: subjects for sid, subjects in overlap.items() if subjects}
        if not overlap:
            continue
        common = overlap
        series.append(candidate)
        if len(series) == 4:
            break
    if len(series) < 4:
        return Comparison(title, outcome="Four separately dated examinations with shared students and subjects are needed.")
    series.reverse()
    days = [(e["start"] - series[0]["start"]).days for e in series]
    observations = [
        {sid: mean(marks[e["id"]][sid][subject] for subject in subjects) for sid, subjects in common.items()}
        for e in series
    ]
    division_observations = [groups(scores, students) for scores in observations]
    changes = tuple(
        theil_sen_change(days, [mean(observed[track]) for observed in division_observations])
        for track, scores in sorted(division_observations[0].items()) if len(scores) >= 3
    )
    return Comparison(
        title, series[0]["name"], series[-1]["name"], mean(observations[0].values()),
        mean(observations[-1].values()), trend_changes=changes,
        detail="Follows the same students and subjects across four examinations in date order.",
    )


def exam_key(exam):
    name = exam["name"].strip().casefold()
    name = re.sub(r"\bterm[\s-]+(iii|ii|i)$", lambda match: f"term {len(match[1])}", name)
    name = re.sub(r"[^a-z0-9]+", "", name)
    return name, exam.get("exam_type_id")


def historical_outcomes(current_data, old_data, current, old, students, old_students, scope, *, by_subject=False):
    """Align named exam series and subject offerings within grade/division tracks."""
    def indexed(data, marks, roster, selected):
        catalog = defaultdict(list)
        for exam in exam_order(data, marks):
            tracks = defaultdict(list)
            for sid, values in marks[exam["id"]].items():
                track = division(roster[sid])
                tracks[track].append((sid, values))
            for track, rows in tracks.items():
                catalog[(track, exam_key(exam))].append((exam["id"], rows))
        matched = {}
        for key, candidates in catalog.items():
            if len(candidates) == 1:
                eid, rows = candidates[0]
                if not selected or eid == selected:
                    matched[key] = rows
        return matched

    first = indexed(old_data, old, old_students, None)
    second = indexed(current_data, current, students, scope.exam)
    before, after = defaultdict(list), defaultdict(list)
    old_subject_marks = defaultdict(lambda: defaultdict(list))
    new_subject_marks = defaultdict(lambda: defaultdict(list))
    for key in first.keys() & second.keys():
        old_subjects = {subject for _, values in first[key] for subject in values}
        new_subjects = {subject for _, values in second[key] for subject in values}
        common = old_subjects & new_subjects
        for target, breakdown, rows in (
            (before, old_subject_marks, first[key]), (after, new_subject_marks, second[key]),
        ):
            for sid, values in rows:
                for subject in common & values.keys():
                    value = values[subject]
                    target[sid].append(value)
                    if by_subject:
                        breakdown[subject][sid].append(value)
    pairs = {None: (before, after)}
    pairs.update({subject: (old_subject_marks[subject], new_subject_marks[subject])
                  for subject in old_subject_marks.keys() & new_subject_marks.keys()})
    return {
        subject: tuple({sid: mean(values) for sid, values in side.items()} for side in sides)
        for subject, sides in pairs.items()
    }


def subject_comparison(data, marks, students, scope):
    names = {
        row["subject_master_id"]: row["subject"] for row in data["records"]
        if row.get("subject_master_id")
    }
    exam = next((e for e in reversed(exam_order(data, marks)) if not scope.exam or e["id"] == scope.exam), None)
    title = "Subject performance"
    if not exam or scope.subject:
        return Comparison(title, outcome="Choose all subjects to compare two subjects taken in the same examination.")
    overlap = defaultdict(int)
    for values in marks[exam["id"]].values():
        for pair in combinations(sorted(values), 2):
            overlap[pair] += 1
    if not overlap:
        return Comparison(title)
    a, b = min(overlap, key=lambda pair: (-overlap[pair], pair))
    rows = marks[exam["id"]]
    previous = {sid: v[a] for sid, v in rows.items() if a in v and b in v}
    current = {sid: rows[sid][b] for sid in previous}
    return compare(title, (names[a], names[b]), previous, current, students, students, paired=True,
                   descriptive=True, detail=f"{exam['name']}, using students who took both subjects.",
                   outcome="The two assessments can differ in difficulty.")


def division_comparison(data, marks, students, scope):
    exams = [exam for exam in exam_order(data, marks) if not scope.exam or exam["id"] == scope.exam]
    for exam in reversed(exams):
        roster = marks[exam["id"]]
        subjects = defaultdict(lambda: defaultdict(list))
        for sid, values in roster.items():
            group = division(students[sid])
            if group[-1]:
                for subject, value in values.items():
                    subjects[group[:2], subject][group[-1]].append(value)
        options = [(sum(map(len, values.values())), key) for key, values in subjects.items() if len(values) >= 2]
        if options:
            _, key = min(options, key=lambda item: (-item[0], item[1]))
            values = subjects[key]
            a, b = sorted(values, key=lambda section: (-len(values[section]), section))[:2]
            subject = next(r["subject"] for r in data["records"] if r.get("subject_master_id") == key[-1])
            return Comparison("Division comparison", f"Division {a.upper()}", f"Division {b.upper()}",
                              mean(values[a]), mean(values[b]), descriptive=True,
                              detail=f"Class {key[0]}, {subject}, {exam['name']}.",
                              outcome="Each division is one group, so the comparison describes the observed marks.")
    return Comparison("Division comparison", outcome="There are no two divisions with marks for the same subject and examination.")


def period(year, previous_year):
    if previous_year is None:
        return None, None
    elapsed = min(year.end_date, localdate()) - year.start_date
    prior_duration = previous_year.end_date - previous_year.start_date
    days = min(elapsed, prior_duration)
    return year.start_date + days, previous_year.start_date + days


def previous_academic_year(year, choices):
    """Use the nearest completed, non-overlapping year in the authorized school."""
    return max(
        (candidate for candidate in choices if candidate.end_date < year.start_date
         and getattr(candidate, "school_id", None) == getattr(year, "school_id", None)),
        key=lambda candidate: (candidate.end_date, candidate.start_date, candidate.id),
        default=None,
    )


def attendance(rows, students, start, end):
    days = defaultdict(dict)
    for sid, date, status, present in rows:
        status = (status or "").strip().lower()
        if sid not in students or not start <= date <= end or status not in {"present", "absent"}:
            continue
        value = status == "present"
        existing = days[sid].get(date, value)
        days[sid][date] = value if value == existing and present == value else None
    return attendance_summary({
        sid: (sum(v is True for v in days.values()), sum(v is False for v in days.values()))
        for sid, days in days.items()
    })


def attendance_summary(counts):
    values = {}
    present = total = 0
    for sid, (yes, no) in counts.items():
        if yes + no:
            values[sid] = 100 * yes / (yes + no)
            present += yes
            total += yes + no
    return values, 100 * present / total if total else None, present, total


def achievement(rows, students, start, end, category):
    if not rows or start > end:
        return {}, 0
    reached = {
        row["student_id"] for row in rows
        if row["student_id"] in students and row["date"] and start <= row["date"] <= end
        and (not category or category == (row["type"] or "").strip())
    }
    return {sid: 100.0 * (sid in reached) for sid in students}, len(reached)


def remedial_comparison(data, marks, students, school, year, scope):
    sessions = RemedialSession.objects.filter(
        school_id=school, academic_year_id=year, student_enrollment__school_id=school,
        student_enrollment__academic_year_id=year, subject__school_id=school,
        student_enrollment_id__in=[s["enrollment_id"] for s in students.values()],
    ).values_list("student_enrollment__student_id", "subject__subject_master_id", "session_date")
    episodes = defaultdict(set)
    for sid, subject, date in sessions:
        episodes[sid, subject].add(date)
    eligible = {sid for sid, _ in episodes}
    exams = exam_order(data, marks)
    index = defaultdict(list)
    for exam in exams:
        for sid, subjects in marks[exam["id"]].items():
            if sid in eligible:
                for subject, value in subjects.items():
                    index[sid, subject].append((exam["start"], value))
    previous, current = defaultdict(list), defaultdict(list)
    for (sid, subject), dates in episodes.items():
        before = [(date, score) for date, score in index[sid, subject] if date < min(dates)]
        after = [(date, score) for date, score in index[sid, subject] if date > max(dates)]
        if scope.exam and (not after or data["exams"].get(scope.exam, {}).get("start") != after[0][0]):
            continue
        if before and after and sum(d == before[-1][0] for d, _ in before) == sum(d == after[0][0] for d, _ in after) == 1:
            previous[sid].append(before[-1][1])
            current[sid].append(after[0][1])
    return compare(
        "Marks before and after remedial support", ("Before support", "After support"),
        {sid: mean(v) for sid, v in previous.items()}, {sid: mean(v) for sid, v in current.items()},
        students, students, paired=True, detail="Changes after recorded sessions may have several causes.",
        outcome="Too few students have dated sessions and comparable marks before and after support.",
    )


def report(school, year_id, years, data, scope, metrics, *, access=None):
    year = next((y for y in years if str(y.id) == str(year_id)), None)
    if not year or not school:
        return {}
    previous_year = previous_academic_year(year, years)
    alpha = settings.STATISTICAL_ALPHA
    threshold = settings.PASS_MARK
    key = hashlib.sha256(repr((school, year.id, getattr(previous_year, "id", None),
                              access, scope, tuple(metrics), alpha, threshold, localdate())).encode()).hexdigest()

    def build():
        current = data if data is not None else ds.load_year(year.id, school, marks_only=True)
        if access:
            current = restrict_data(current, year.id, access)
        return build_report(school, year, previous_year, current, scope, metrics, alpha, threshold, access=access)

    return dashboard_data(
        "statistical-report-v6", key, build,
    )


def build_report(school, year, previous_year, data, scope, metrics, alpha, threshold, *, access=None):
    students = selected_students(data, scope)
    marks = valid_marks(data, students, scope)
    previous, current, labels = exam_comparison(data, marks, scope)
    historical = {"historical", "class_history", "pass_rate", "attendance", "achievements", "subject_history"}
    older_data = ds.load_year(previous_year.id, school, marks_only=True) if previous_year and historical.intersection(metrics) else None
    if older_data and access:
        older_data = restrict_data(older_data, previous_year.id, access)
    old_students = selected_students(older_data, scope) if older_data else {}
    previous_label = previous_year.name if previous_year else ""
    year_labels = (previous_label, year.name)
    results = {}
    if {"exam", "exam_pass", "trend"}.intersection(metrics):
        results["exam"] = compare("Examination progress", labels, previous, current, students, students,
                                  paired=True, detail="Uses students and subjects marked in both examinations.")
        p, c = rates(previous, current, threshold)
        pass_detail = f"Uses each matched student's average and the {threshold}% pass mark."
        if p and c:
            pass_detail += f" {sum(value > 0 for value in p):,} met the pass mark earlier and {sum(value > 0 for value in c):,} met it later, out of {len(c):,} matched students."
        results["exam_pass"] = compare("Matched students meeting the pass mark", labels, p, c, students,
                                      students, paired=True, detail=pass_detail)
        results["trend"] = exam_trend(data, marks, students, scope)
    if "subjects" in metrics:
        results["subjects"] = subject_comparison(data, marks, students, scope)
    if "current_pass" in metrics:
        exam = next((e for e in reversed(exam_order(data, marks)) if not scope.exam or e["id"] == scope.exam), None)
        scores = [mean(values.values()) for values in marks[exam["id"]].values()] if exam else []
        if scores:
            passed = sum(score >= threshold for score in scores)
            if scope.student:
                results["current_pass"] = Comparison(
                    "Performance against the pass mark", "Pass mark", f"{exam['name']} average",
                    threshold, scores[0], descriptive=True,
                    outcome="Uses this student's recorded marks for the selected subjects.",
                )
            else:
                results["current_pass"] = Comparison(
                    "Pass and below-pass rates", current_label=f"{exam['name']} pass rate",
                    current=100 * passed / len(scores), descriptive=True,
                    detail=f"{passed:,} students met the pass mark. {len(scores)-passed:,} of {len(scores):,} evaluated students were below it ({100*(len(scores)-passed)/len(scores):.1f}%).",
                )
        else:
            results["current_pass"] = Comparison("Pass mark and recorded results")
    if "divisions" in metrics:
        results["divisions"] = division_comparison(data, marks, students, scope)
    if "division_history" in metrics:
        for track in sorted(groups(current, students)):
            p = {sid: value for sid, value in previous.items() if division(students[sid]) == track}
            c = {sid: current[sid] for sid in p}
            results[f"division:{track}"] = compare(
                f"Class {track[0]} division {track[-1].upper()} progress", labels, p, c, students, students,
                paired=True, descriptive=True, outcome="This comparison follows one division across its examinations.",
            )
    if {"historical", "class_history", "pass_rate", "subject_history"}.intersection(metrics):
        p, c = ({}, {})
        subject_outcomes = {}
        if older_data and not scope.student:
            old_marks = valid_marks(older_data, old_students, scope)
            subject_outcomes = historical_outcomes(
                data, older_data, marks, old_marks, students, old_students, scope,
                by_subject="subject_history" in metrics,
            )
            p, c = subject_outcomes.pop(None)
        if scope.student and older_data:
            # Follow the same identity even when the student advances a grade.
            pupil = Scope(student=scope.student, subject=scope.subject, subject_type=scope.subject_type)
            old_students = selected_students(older_data, pupil)
            old_marks = valid_marks(older_data, old_students, pupil)
            old_exams = exam_order(older_data, old_marks)
            new_exams = exam_order(data, marks)
            if old_exams and new_exams:
                new_exam = next((e for e in new_exams if e["id"] == scope.exam), None) if scope.exam else new_exams[-1]
                matches = [e for e in old_exams if new_exam and exam_key(e) == exam_key(new_exam)]
                if len(matches) == 1:
                    p, c = paired_students(old_marks[matches[0]["id"]], marks[new_exam["id"]])
                    before = old_marks[matches[0]["id"]].get(scope.student, {})
                    after = marks[new_exam["id"]].get(scope.student, {})
                    subject_outcomes = {
                        subject: ({scope.student: before[subject]}, {scope.student: after[subject]})
                        for subject in before.keys() & after.keys()
                    }
        detail = "Uses matching examination names and shared subjects. Year groups may include different students."
        if scope.student:
            detail = "Follows the same student in matching examinations and subjects."
        results["historical"] = compare("Academic-year performance", year_labels, p, c, old_students, students, detail=detail)
        if "class_history" in metrics:
            prior_classes, current_classes = defaultdict(dict), defaultdict(dict)
            for target, values, roster in ((prior_classes, p, old_students), (current_classes, c, students)):
                for sid, value in values.items():
                    target[roster[sid]["class"]][sid] = value
            for cls in sorted(prior_classes.keys() & current_classes.keys(), key=ds.natural):
                results[f"class:{cls}"] = compare(
                    f"Class {cls} across academic years", year_labels, prior_classes[cls], current_classes[cls],
                    old_students, students, detail=detail,
                )
        p, c = rates(p, c, threshold)
        results["pass_rate"] = compare("Students meeting the pass mark", year_labels, p, c, old_students, students, detail=detail)
        if "subject_history" in metrics:
            names = {
                row["subject_master_id"]: row["subject"] for row in data["records"]
                if row.get("subject_master_id")
            }
            for sid in sorted(subject_outcomes, key=lambda key: (names[key].casefold(), key)):
                previous_marks, current_marks = subject_outcomes[sid]
                results[f"subject:{sid}"] = compare(
                    f"{names[sid]} across academic years", year_labels, previous_marks,
                    current_marks, old_students, students, detail=detail,
                )
            if not subject_outcomes:
                results["subject_history"] = Comparison(
                    "Subject performance across academic years",
                    outcome="There are no matching subject and examination records across these academic years.",
                )
    end, prior_end = period(year, previous_year)
    end = end or min(year.end_date, localdate())
    if "attendance" in metrics:
        previous_counts = ds.historical_attendance_days(
            previous_year.id, school, previous_year.start_date, prior_end, list(old_students)
        ) if old_students else {}
        p, old_pct, old_present, old_days = attendance_summary(previous_counts)
        current_rows = (
            (sid, row["date"], row["status"], row["is_present"])
            for sid, days in data.get("attendance_daily_by_student", {}).items() if sid in students
            for row in days
        )
        if "attendance_daily_by_student" in data:
            c, pct, present, days = attendance(current_rows, students, year.start_date, end)
        else:
            counts = ds.historical_attendance_days(year.id, school, year.start_date, end, list(students)) if students else {}
            c, pct, present, days = attendance_summary(counts)
        detail = f"Recorded present days: {present:,} of {days:,} student-days." if days else ""
        if old_days:
            detail += f" The earlier period had {old_present:,} present days out of {old_days:,} recorded student-days."
        if access and access.role != "principal" and (scope.subject or scope.exam):
            detail += " Attendance follows the selected enrollment and academic year."
        results["attendance"] = compare("Attendance across academic years", year_labels, p, c, old_students,
                                       students, detail=detail, totals=(old_pct, pct), descriptive=bool(scope.student),
                                       outcome="These figures describe attendance days recorded for this student." if scope.student else "")
    if "achievements" in metrics:
        old_achievements = ds.historical_achievements(previous_year.id, school) if old_students else ()
        p, old_count = achievement(old_achievements, old_students, previous_year.start_date, prior_end, scope.category) if old_students else ({}, 0)
        current_achievements = data.get("achievements")
        if current_achievements is None and students:
            current_achievements = ds.historical_achievements(year.id, school)
        c, count = achievement(current_achievements, students, year.start_date, end, scope.category)
        detail = f"{count:,} of {len(c):,} enrolled students had a recorded achievement." if c else ""
        if p:
            detail += f" The earlier period recorded achievements for {old_count:,} of {len(p):,} enrolled students."
        results["achievements"] = compare(
            "Students with recorded achievements", year_labels, p, c, old_students, students, detail=detail,
            descriptive=True, outcome="Recording coverage and eligibility for specific activities are unavailable.",
        )
    if "remedial" in metrics:
        results["remedial"] = remedial_comparison(data, marks, students, school, year.id, scope)
    presented = {}
    subjects = tuple(key for key in results if key.startswith("subject:"))
    classes = tuple(key for key in results if key.startswith("class:"))
    families = (("exam", "exam_pass", "trend"), ("historical", "pass_rate"), subjects, classes)
    assigned = {key for family in families for key in family}
    families += tuple((key,) for key in results if key not in assigned)
    for family in families:
        keys = [key for key in family if key in results]
        presented.update(zip(keys, interpretations([results[key] for key in keys], alpha)))
    return {key: presented[key] for key in results if key in metrics or key.startswith(("division:", "subject:", "class:"))}
