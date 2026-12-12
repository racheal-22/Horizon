"""Historical inputs for existing card calculations, without changing their cohorts."""
from collections import Counter, defaultdict
from functools import cached_property

from django.utils.timezone import localdate

from app.dashboard_cache import dashboard_data
from app.statistical_engine import percentage
from app.statistical_reports import exam_key, period, previous_academic_year
from app.views.principal import dataset as ds


class History:
    def __init__(self, school_id, years, selected_year):
        self.school_id = school_id
        self.current = next((year for year in years if str(year.id) == str(selected_year)
                             and getattr(year, "school_id", school_id) == school_id), None)
        self.previous = previous_academic_year(self.current, years) if self.current else None
        self.ends = period(self.current, self.previous) if self.previous else (None, None)

    def __bool__(self):
        return self.previous is not None and self.ends[0] >= self.current.start_date

    @cached_property
    def previous_data(self):
        return ds.load_year(self.previous.id, self.school_id, marks_only=True) if self else {}

    def roster(self, **filters):
        return ds.students_in(self.previous_data, **filters) if self else []

    def count_points(self, before, after):
        return [(f"{self.previous.name}", before), (f"{self.current.name}", after)]

    def achievement_rows(self, year):
        return dashboard_data("historical-achievement-records", f"{self.school_id}:{year.id}",
                              lambda: ds.historical_achievements(year.id, self.school_id))

    def comparable_marks(self, data, current_rows, previous_roster, *, subject_type="", exam=None, group=None):
        """Require equivalent observed exam, grade and subject coverage.

        The previous roster is scoped by the caller using its existing filters.
        Open years compare the elapsed part of the previous year. A selected exam
        must map uniquely to its earlier exam series.
        Grouped comparisons can use equivalent coverage for one displayed series
        even when a different series has no matching assessment history.
        """
        if not self or not current_rows or not previous_roster:
            return None
        older = self.previous_data
        selected_key = exam_key(data["exams"][exam]) if exam in data["exams"] else None
        if exam and (not selected_key or selected_key[1] is None):
            return None
        cutoff = self.previous.end_date if localdate() >= self.current.end_date else self.ends[1]
        ids = {student["id"] for student in previous_roster}
        previous_rows = []
        for row in older["records"]:
            if row["student_id"] not in ids or row["pct"] is None or (subject_type and row["type"] != subject_type):
                continue
            entry = older["exams"].get(row["exam_id"])
            if entry and entry.get("start") and self.previous.start_date <= entry["start"] <= cutoff:
                if not selected_key or exam_key(entry) == selected_key:
                    previous_rows.append(row)

        def coverage(dataset, rows, start, end):
            used_exams = {}
            keys = set()
            verified = set()
            for row in rows:
                assessment = dataset["exams"].get(row["exam_id"])
                student = dataset["students"][row["student_id"]]
                if (not assessment or not assessment.get("start") or not start <= assessment["start"] <= end
                        or not percentage(row["pct"])
                        or student.get("ambiguous_enrollment")):
                    return None
                key = exam_key(assessment)
                if not key[0] or key[1] is None:
                    return None
                if used_exams.setdefault(key, row["exam_id"]) != row["exam_id"]:
                    return None
                series = (student["class"], key, row["subject"].strip().casefold(), row["type"])
                keys.add(series)
                if row.get("valid_for_statistics"):
                    verified.add(series)
            # Preserve the dashboard's recorded-mark calculation while requiring
            # actual evaluated work in every included series in both periods.
            return keys if keys == verified else None

        def comparable(now, before):
            current_coverage = coverage(data, now, self.current.start_date, min(self.current.end_date, localdate()))
            previous_coverage = coverage(older, before, self.previous.start_date, cutoff)
            return bool(current_coverage and current_coverage == previous_coverage)

        if not group:
            return previous_rows if comparable(current_rows, previous_rows) else None
        now_groups, before_groups = defaultdict(list), defaultdict(list)
        for row in current_rows:
            now_groups[group(row, data)].append(row)
        for row in previous_rows:
            before_groups[group(row, older)].append(row)
        return [row for key, before in before_groups.items() if key in now_groups and comparable(now_groups[key], before)
                for row in before]

    def achievement_counts(self, students, previous_students, displayed_count, *, category="", current_rows=None, include_students=False):
        if not self or students == set() or previous_students == set():
            return None
        current = self.achievement_rows(self.current) if current_rows is None else current_rows
        previous = self.achievement_rows(self.previous)
        if not current or not previous:
            return None

        def counts(rows, roster, year, end):
            records = Counter()
            students_by_category = defaultdict(set)
            for row in rows:
                student_id = row["student_id"]
                name = (row["type"] or "").strip()
                if ((roster is None or student_id in roster)
                        and row["date"] and year.start_date <= row["date"] <= end
                        and (not category or name == category)):
                    records[name] += 1
                    if include_students:
                        students_by_category[name].add(student_id)
            return records, students_by_category

        now, now_students = counts(current, students, self.current, self.ends[0])
        if sum(now.values()) != displayed_count:
            return None
        before, before_students = counts(previous, previous_students, self.previous, self.ends[1])
        if include_students:
            return before, now, before_students, now_students
        return before, now
