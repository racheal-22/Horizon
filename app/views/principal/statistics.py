"""Bindings to the exact values used by existing Principal components."""
from collections import Counter, defaultdict
from statistics import mean

from django.conf import settings

from app.count_display import count_with_share
from app.historical_comparisons import History
from app.interpretation_placement import bind, bind_family, chart_points, largest_change, range_points, recorded, recorded_counts
from app.statistical_engine import Comparison, percentage
from app.statistical_reports import Scope, attendance, division, valid_marks
from app.views.principal import dataset as ds


# Chart IDs are reused across pages, so the page is part of the destination.
CHART_COMPONENTS = {
    ("School Analysis", "c1"): ("principal.school.class_marks", "class_mark_average", "Class averages"),
    ("School Analysis", "c3"): ("principal.school.exam_marks", "exam_mark_average", "Recorded examination averages"),
    ("School Analysis", "c6"): ("principal.school.support_marks", "below_pass_class_average", "Average marks of students below the pass mark"),
    ("Subject Strength", "c2"): ("principal.subject.class_marks", "subject_mark_average", "Recorded subject averages"),
    ("Division Ranking", "c1"): ("principal.division.chart", "division_mark_average", "Division averages"),
    ("Student Analysis", "student-subject-performance-chart"): ("principal.student.subject_chart", "subject_mark_average", "Recorded subject averages"),
}

def exam_comparisons(rows, record_context):
    """Test only when the displayed mark rows form a complete paired comparison."""
    if len(rows) < 2:
        return {}
    before, after = rows[-2:]
    labels = before["exam"], after["exam"]
    if labels[0] == labels[1]:
        return {}
    pairs = {"avg": [], "pass": []}
    comparable_period = False
    paired = False
    if record_context:
        data, records, exam_ids = record_context
        left, right = exam_ids[-2:]
        old_exam, new_exam = data["exams"][left], data["exams"][right]
        comparable_period = (
            old_exam.get("start") and new_exam.get("start") and old_exam["start"] < new_exam["start"]
            and old_exam.get("exam_type_id") is not None and old_exam["exam_type_id"] == new_exam.get("exam_type_id")
        )
        indexed = valid_marks({"records": (row for row in records if row["exam_id"] in (left, right))},
                              data["students"], Scope()) if comparable_period else {}
        first, last = indexed.get(left, {}), indexed.get(right, {})
        paired = (
            bool(first) and first.keys() == last.keys()
            and all(first[sid].keys() == last[sid].keys() for sid in first)
            and sum(map(len, first.values())) == before["n"]
            and sum(map(len, last.values())) == after["n"]
        )
        if paired:
            tracks = defaultdict(list)
            for sid in first:
                track = division(data["students"][sid])
                if track[-1]:
                    tracks[track].append(sid)
            for sids in tracks.values():
                if len(sids) < 3:
                    continue
                a = [score for sid in sids for score in first[sid].values()]
                b = [score for sid in sids for score in last[sid].values()]
                pairs["avg"].append((mean(a), mean(b)))
                pairs["pass"].append((mean(100 * (v >= settings.PASS_MARK) for v in a),
                                      mean(100 * (v >= settings.PASS_MARK) for v in b)))

    def comparison(field, title, detail):
        if paired:
            outcome = ""
        elif comparable_period:
            outcome = "The marks counted in both examinations could not be matched reliably."
        else:
            outcome = "The displayed examinations are recorded separately and do not support a like-for-like test."
        return Comparison(title, *labels, before[field], after[field], pairs[field], detail=detail,
                          descriptive=not comparable_period, outcome=outcome)
    return bind_family([
        ("principal.exam.average_kpi", "exam_mark_average",
         comparison("avg", "Examination average marks", "These are averages of the marks counted in each examination.")),
        ("principal.exam.pass_kpi", "exam_mark_pass_rate",
         comparison("pass", "Marks meeting the pass threshold",
                    f"Of the marks counted, {before['pass']:g}% of {before['n']:,} and "
                    f"{after['pass']:g}% of {after['n']:,} met the {settings.PASS_MARK}% threshold, respectively.")),
    ])


def attendance_insight(card, data, context, year):
    """Confirm that the monthly chart totals describe unique recorded student-days."""
    if not context or not year:
        return None
    students, totals = context
    points = [(label, value) for label, value in chart_points(card) if percentage(value)][-2:]
    if len(points) != 2:
        return None
    by_month = {label[:3].lower(): [] for label, _ in points}
    for sid in students:
        for row in data.get("attendance_daily_by_student", {}).get(sid, ()):
            month = row["date"].strftime("%b").lower()
            if month in by_month:
                by_month[month].append((sid, row["date"], row["status"], row["is_present"]))
    detail = []
    for label, shown in points:
        month = label[:3].lower()
        _, rate, present, days = attendance(by_month[month], students, year.start_date, year.end_date)
        if not days or [present, days] != list(totals.get(month, ())) or abs(rate - shown) > 0.05:
            return None
        detail.append(f"{label}: {count_with_share(present, days)} present out of {days:,} recorded student-days.")
    return recorded("principal.school.attendance", "monthly_attendance_rate", "Monthly attendance",
                    points, detail=" ".join(detail))


def attach(ctx, data, filters, page, school_id):
    for card in ctx.get("charts", ()):
        component = CHART_COMPONENTS.get((page, card["id"]))
        if component:
            points = [(label, value) for label, value in chart_points(card) if percentage(value)]
            if page == "School Analysis" and card["id"] == "c3":
                points = points[-2:]
            else:
                points = range_points(points)
            card["insight"] = recorded(*component, points, detail="Uses the percentages displayed in this chart.")
        if page == "School Analysis" and card["id"] == "c2":
            counts = list(chart_points(card))
            total = sum(count for _, count in counts)
            if total:
                card["insight"] = recorded(
                    "principal.school.pass_chart", "overall_student_pass_share", "Pass and below-pass shares",
                    [(label, 100 * count / total) for label, count in counts],
                    detail=f"Both shares are based on the same {total:,} students with an overall mark.",
                    outcome="These are complementary shares of the same group.",
                )
        if page == "School Analysis" and card["id"] == "c4":
            year = next((year for year in ctx.get("years", ()) if str(year.id) == str(filters.year)), None)
            card["insight"] = attendance_insight(card, data, ctx.get("attendance_note_context"), year)

    if page == "Division Ranking":
        rows = ctx.get("rows", ())
        ctx["division_table_insight"] = recorded(
            "principal.division.table", "division_mark_average", "Division averages",
            range_points((f"Division {row['d']}", row["avg"]) for row in rows),
            detail="Uses the averages in this ranking table.",
        )
        eligible = [row for row in rows if row["n"]]
        if len(eligible) >= 2:
            ranked = sorted(eligible, key=lambda row: (row["low"] / row["n"], row["d"]))
            divisions = (ranked[0], ranked[-1])
            for card in ctx.get("kpis", ()):
                if card["label"] == f"Students Below {settings.PASS_MARK}%":
                    card["insight"] = recorded(
                        "principal.division.below_pass_kpi", "ranked_students_below_pass_rate",
                        "Below-pass rates by division",
                        [(f"Division {row['d']}", 100 * row["low"] / row["n"]) for row in divisions],
                        detail=" ".join(f"Division {row['d']}: {count_with_share(row['low'], row['n'])} of {row['n']:,} ranked students were below the pass mark."
                                        for row in divisions),
                    )
    if page == "Student Analysis":
        ctx["student_subject_insight"] = next(
            (card.get("insight") for card in ctx.get("charts", ()) if card["id"] == "student-subject-performance-chart"), None,
        )
    if page == "Examination Analysis":
        rows = ctx.get("rows", ())
        record_context = (data, *ctx["exam_note_context"]) if "exam_note_context" in ctx else None
        if filters.exam and record_context:
            exam_ids = record_context[2]
            index = exam_ids.index(filters.exam) if filters.exam in exam_ids else 0
            table_rows = rows[max(index - 1, 0):index + 1]
            notes = exam_comparisons(rows, record_context) if index == len(rows) - 1 else {}
        else:
            table_rows = rows[-2:]
            notes = exam_comparisons(rows, record_context)
        for card in ctx.get("kpis", ()):
            slot = {"Overall Average Marks": "principal.exam.average_kpi",
                    "Student Pass Percentage": "principal.exam.pass_kpi"}.get(card["label"])
            if slot in notes:
                card["insight"] = notes[slot]
        if len(table_rows) >= 2:
            ctx["exam_table_insight"] = recorded_counts(
                "principal.exam.table", "exam_mark_row_count", "Marks counted by examination",
                [(row["exam"], row["n"]) for row in table_rows],
                detail="These totals count the mark rows shown in the table. One student can have multiple marks.",
                outcome="The counts describe recorded marks and can differ because assessment coverage changed.",
            )
    attach_history(ctx, data, filters, page, school_id)


def attach_history(ctx, data, filters, page, school_id):
    if page not in {"School Analysis", "Subject Strength", "Division Ranking", "Remedial Support", "Student Achievements"}:
        return
    history = History(school_id, ctx.get("years", ()), filters.year)
    if not history:
        return
    cards = {card["label"]: card for card in ctx.get("kpis", ())}
    charts = {card["id"]: card for card in ctx.get("charts", ())}
    grades = ds.ACADEMIC_GROUPS.get(ctx.get("selected_group")) or filters.stream_grades
    roster = history.roster(
        cls=filters.cls,
        div="" if page == "Remedial Support" else filters.div,
        stream="" if page == "Remedial Support" else filters.stream,
        grades=None if page == "Remedial Support" or page == "Student Achievements" else grades,
    )
    if filters.student and page != "Remedial Support":
        roster = [student for student in roster if student["id"] == filters.student]
    if not roster:
        return
    ids = {student["id"] for student in roster}
    before_data = history.previous_data

    if page == "School Analysis":
        students, marks, overall, achievements = ctx["school_history_source"]
        put(cards, "Total Students", recorded_counts(
            "principal.school.enrolment_kpi", "school_enrolment_count", "Recorded enrolment across academic years",
            history.count_points(len(ids), len(students)),
            detail="Uses the recorded rosters for the selected class and school filters.",
            outcome="These are roster totals. Enrolment can still change in an open year.",
        ))
        previous = history.comparable_marks(data, marks, roster, subject_type=filters.stype, exam=filters.exam)
        if previous:
            earlier = ds.student_overall(before_data, ids, previous)
            marks_rate_cards(history, cards, earlier, overall)
        if "c1" in charts:
            class_marks = previous or history.comparable_marks(
                data, marks, roster, subject_type=filters.stype, exam=filters.exam,
                group=lambda row, dataset: dataset["students"][row["student_id"]]["class"],
            )
            if class_marks:
                historical_chart(history, charts["c1"], class_marks, "class_mark_average",
                                 "principal.school.class_marks", lambda row: before_data["students"][row["student_id"]]["class"])
        achievement_history(history, cards, charts, students, ids, len(achievements),
                            "No. of Achievements across all categories", "principal.school.achievement_kpi",
                            "school_achievement_record_count", "principal.school.achievement_chart", "c5",
                            current_rows=achievements)
    elif page == "Subject Strength" and "c2" in charts:
        previous = history.comparable_marks(data, ctx["subject_history_source"], roster,
                                            subject_type=filters.stype, exam=filters.exam,
                                            group=lambda row, dataset: row["subject"])
        if previous:
            historical_chart(history, charts["c2"], previous, "subject_mark_average",
                             "principal.subject.class_marks", lambda row: row["subject"])
    elif page == "Division Ranking" and ctx.get("rows"):
        previous = history.comparable_marks(data, ctx["division_history_source"], roster,
                                            subject_type=filters.stype, exam=filters.exam)
        if previous:
            earlier = ds.student_overall(before_data, ids, previous)
            ranked = defaultdict(list)
            for sid, value in earlier.items():
                ranked[before_data["students"][sid]["division"]].append(value)
            rank_history(history, ctx, ranked)
    elif page == "Remedial Support" and "remedial_history_source" in ctx:
        marks, evaluated, flagged, build_rows = ctx["remedial_history_source"]
        previous = history.comparable_marks(data, marks, roster)
        if previous and evaluated:
            rows = build_rows(before_data, previous)
            earlier_flagged = len({row["student_id"] for row in rows})
            earlier_evaluated = len({row["student_id"] for row in previous})
            cards["Students Requiring Support"]["insight"] = rate_note(
                history, "principal.support.student_kpi", "students_flagged_for_support", "Students flagged for support",
                earlier_flagged, earlier_evaluated, flagged, evaluated, "flagged for support",
            )
            if "c1" in charts:
                previous_cases = Counter(row["subject"] for row in rows)
                visible = dict(chart_points(charts["c1"]))
                prior_subjects = {row["subject"] for row in previous}
                match = largest_change({subject: previous_cases[subject] for subject in prior_subjects}, visible)
                if match:
                    subject, old, new = match
                    charts["c1"]["insight"] = recorded_counts(
                        "principal.support.subject_chart", "below_pass_case_count_by_subject",
                        f"{subject} below-pass cases", history.count_points(old, new),
                        detail="Largest recorded case-count change for a displayed subject with matching assessment coverage.",
                        outcome="These counts identify a need for support. They do not measure the effect of an intervention.",
                    )
    elif page == "Student Achievements":
        students, items = ctx["achievement_history_source"]
        achievement_history(history, cards, charts, students, ids, len(items), "Total Student Achievements",
                            "principal.achievements.total_kpi", "class_achievement_record_count",
                            "principal.achievements.category_chart", "c1", current_rows=items,
                            category=ctx["selected_achievement_category"], chart_counts_students=True)


def put(cards, label, insight):
    if label in cards and insight:
        cards[label]["insight"] = insight


def rate_note(history, component, metric, title, old_n, old_total, new_n, new_total, description):
    if not old_total or not new_total:
        return None
    change = new_n - old_n
    direction = "increased" if change > 0 else "decreased"
    relative = f" ({abs(change) / old_n:.1%})" if old_n and change else ""
    count_change = (f" The count {direction} by {abs(change):,}{relative}."
                    if change else " The recorded count stayed the same.")
    return recorded(
        component, metric, title, history.count_points(100 * old_n / old_total, 100 * new_n / new_total),
        detail=f"{history.previous.name}: {count_with_share(old_n, old_total)} of {old_total:,} evaluated students {description}. "
               f"{history.current.name}: {count_with_share(new_n, new_total)} of {new_total:,} {description}.{count_change}",
        outcome="The periods can include different students. This describes the recorded rates.",
    )


def marks_rate_cards(history, cards, earlier, current):
    old_pass = sum(score >= settings.PASS_MARK for score in earlier.values())
    new_pass = sum(score >= settings.PASS_MARK for score in current.values())
    put(cards, "Overall Pass Percentage", rate_note(
        history, "principal.school.pass_kpi", "overall_student_pass_rate", "Pass rate across academic years",
        old_pass, len(earlier), new_pass, len(current), "met the pass mark",
    ))
    put(cards, "No of Students Requiring Remedial", rate_note(
        history, "principal.school.below_pass_kpi", "overall_student_below_pass_rate", "Below-pass counts and rates",
        len(earlier) - old_pass, len(earlier), len(current) - new_pass, len(current), "were below the pass mark",
    ))


def historical_chart(history, chart, previous, metric, component, group):
    marks = defaultdict(list)
    for row in previous:
        marks[group(row)].append(row["pct"])
    before = {label: ds.avg(values) for label, values in marks.items()}
    match = largest_change(before, {label: value for label, value in chart_points(chart) if percentage(value)})
    if match:
        label, old, new = match
        chart["insight"] = recorded(
            component, metric, f"{label} across comparable academic years", history.count_points(old, new),
            detail="Largest observed change among the displayed groups with matching assessment coverage.",
            outcome="The cohorts can differ. These are recorded averages.",
        )


def rank_history(history, ctx, earlier):
    rows = ctx["rows"]
    before = {label: ds.avg(values) for label, values in earlier.items()}
    after = {row["d"]: row["avg"] for row in rows}
    if (before.keys() != after.keys() or len(set(before.values())) != len(before)
            or len(set(after.values())) != len(after)):
        return
    old_ranks = {label: rank for rank, label in enumerate(sorted(before, key=before.get, reverse=True), 1)}
    match = largest_change(old_ranks, {row["d"]: row["rank"] for row in rows})
    if not match:
        return
    division_label, old, new = match
    ctx["division_table_insight"] = bind("principal.division.rank_history", "comparable_division_rank", Comparison(
        f"Division {division_label} rank movement", history.previous.name, history.current.name, old, new,
        descriptive=True, unit="rank",
        detail=f"Average marks were {before[division_label]:.1f}% and {after[division_label]:.1f}%. This is a largest rank movement among the same {len(rows)} divisions.",
        outcome="Rank describes performance relative to the other divisions in each year.",
    ))


def achievement_history(history, cards, charts, students, earlier_students, total, label, component, metric,
                        category_component, chart_id, *, current_rows, category="", chart_counts_students=False):
    counts = history.achievement_counts(
        students, earlier_students, total, category=category, current_rows=current_rows, include_students=True
    )
    if counts is None:
        return
    previous, current, before_students, now_students = counts
    put(cards, label, recorded_counts(
        component, metric, "Achievement records across academic years",
        history.count_points(sum(previous.values()), sum(current.values())),
        detail="Uses the selected group and equal reporting windows.",
        outcome="Award opportunities and eligible populations may differ between years.",
    ))
    chart = charts.get(chart_id)
    if chart:
        if chart_counts_students:
            previous = {name: len(ids) for name, ids in before_students.items()}
            current = {name: len(ids) for name, ids in now_students.items()}
        plotted = dict(chart_points(chart))
        match = largest_change(previous, {key: value for key, value in plotted.items()
                                          if value == current.get(key) and key in previous})
        if match:
            name, old, new = match
            metric = "achieving_student_count_by_category" if chart_counts_students else "achievement_record_count_by_category"
            title = f"Students with {name} achievements across academic years" if chart_counts_students else f"{name} awards across academic years"
            chart["insight"] = recorded_counts(
                category_component, metric, title,
                history.count_points(old, new), detail="Largest recorded change among categories with records in both periods.",
                outcome="Award opportunities and eligible populations may differ between years.",
            )
