import re
from collections import defaultdict
from django.db.models import Q

from app.models import (
    AcademicYear,
    BehaviourAnalysis,
    Division,
    Subject,
)
from app.views.principal.dataset import normalize_class_and_stream

NEGATIVE_BEHAVIOUR_KEYWORDS = (
    "notorious", "noise", "noisy", "distract", "disrupt", "talking",
    "chatter", "miss", "missed", "inconsistent", "irregular", "weak",
    "tardiness", "late", "copying", "restless", "off-task",
)

POSITIVE_BEHAVIOUR_KEYWORDS = (
    "well-behaved", "disciplined", "attentive", "focused", "exemplary",
    "diligently", "consistently", "above 90%", "cheerful", "cooperative",
    "self-driven", "high accuracy",
)


def resolve_academic_year_name(school_id: int, year_param) -> str:
    """Converts Filters.year (AcademicYear.id) into its 'YYYY-YYYY' name string."""
    val = str(year_param or "").strip()
    if not val:
        return ""
    if val.isdigit():
        yr_obj = AcademicYear.objects.filter(id=int(val), school_id=school_id).first()
        return yr_obj.name if yr_obj else ""
    return val


def _get_last_five_years(school_id: int, selected_year_name: str) -> list[str]:
    """Returns up to 5 academic year names ending at `selected_year_name`."""
    qs_years = list(
        AcademicYear.objects.filter(school_id=school_id)
        .order_by("start_date", "name")
        .values_list("name", flat=True)
        .distinct()
    )

    if selected_year_name and selected_year_name in qs_years:
        idx = qs_years.index(selected_year_name)
        return qs_years[max(0, idx - 4) : idx + 1]

    match = re.match(r"^(\d{4})-(\d{4})$", str(selected_year_name or "").strip())
    if match:
        end_start = int(match.group(1))
        return [f"{y}-{y + 1}" for y in range(end_start - 4, end_start + 1)]

    return [selected_year_name] if selected_year_name else []


def _classify_behaviour_text(text: str) -> str:
    lower = (text or "").lower()
    neg_hits = sum(1 for kw in NEGATIVE_BEHAVIOUR_KEYWORDS if kw in lower)
    pos_hits = sum(1 for kw in POSITIVE_BEHAVIOUR_KEYWORDS if kw in lower)
    if neg_hits > pos_hits:
        return "negative"
    if pos_hits > neg_hits:
        return "positive"
    return "neutral"


def _class_name_filter(class_name: str, stream: str = "") -> Q:
    """
    Matches both School 1 ('11', '12') and School 2 ('11 - Science', '12 - Commerce')
    when F.cls is '11' or '12'.
    """
    cls_clean = str(class_name or "").strip()
    stream_clean = str(stream or "").strip()

    if cls_clean in ("11", "12"):
        if stream_clean:
            return (
                Q(class_name__iexact=f"{cls_clean} - {stream_clean}")
                | Q(class_name__iexact=f"{cls_clean}-{stream_clean}")
                | Q(class_name__iexact=cls_clean)
            )
        return Q(class_name__iexact=cls_clean) | Q(class_name__istartswith=f"{cls_clean} -") | Q(class_name__istartswith=f"{cls_clean}-")

    return Q(class_name__iexact=cls_clean)


def _db_class_filter(class_name: str, stream: str = "") -> Q:
    """Matches Class.name in the relational tables across School 1 and School 2."""
    cls_clean = str(class_name or "").strip()
    stream_clean = str(stream or "").strip()

    if cls_clean in ("11", "12"):
        if stream_clean:
            return (
                Q(class_ref__name__iexact=f"{cls_clean} - {stream_clean}")
                | Q(class_ref__name__iexact=f"{cls_clean}-{stream_clean}")
                | Q(class_ref__name__iexact=cls_clean, class_ref__stream__icontains=stream_clean)
                | Q(class_ref__name__iexact=cls_clean)
            )
        return Q(class_ref__name__iexact=cls_clean) | Q(class_ref__name__istartswith=f"{cls_clean} -") | Q(class_ref__name__istartswith=f"{cls_clean}-")

    return Q(class_ref__name__iexact=cls_clean)


def _collect_division_context(
    school_id: int,
    class_name: str,
    selected_year_param,
    division_marks: list[dict],
    stream: str = "",
) -> dict:
    """
    Collects 5-year behaviour logs, current academic performance, and assigned
    Class Teachers + Subject Teachers using the exact Division & Subject schema.
    """
    selected_year_name = resolve_academic_year_name(school_id, selected_year_param)
    five_years = _get_last_five_years(school_id, selected_year_name)

    # 1. 5-Year Behaviour Analysis records
    behaviours = BehaviourAnalysis.objects.filter(
        _class_name_filter(class_name, stream),
        school_id=school_id,
        academic_year__in=five_years,
    ).order_by("division", "academic_year")

    behaviour_by_div = defaultdict(list)
    for b in behaviours:
        norm_b = normalize_class_and_stream(b.class_name, b.division)
        if stream and norm_b["stream"] and norm_b["stream"].casefold() != stream.casefold():
            continue
        div_key = norm_b["section"]  # Maps 'A - PCM' -> 'A' so it matches division_marks
        behaviour_by_div[div_key].append({
            "year": b.academic_year,
            "description": b.behaviour_description,
            "sentiment": _classify_behaviour_text(b.behaviour_description),
        })

    # 2. Fetch imported Division rows for those 5 academic years
    divisions_qs = (
        Division.objects.filter(
            _db_class_filter(class_name, stream),
            Q(school_id=school_id) | Q(school__isnull=True),
            class_ref__school_id=school_id,
            academic_year__name__in=five_years,
        )
        .select_related("class_ref", "class_teacher", "academic_year")
        .order_by("name", "academic_year__start_date")
    )

    div_id_to_meta = {}
    class_teachers_by_div = defaultdict(dict)

    for div in divisions_qs:
        norm = normalize_class_and_stream(div.class_ref.name, div.name)
        # Keep division label consistent with dataset.py ('A', 'B', etc.)
        div_label = norm["section"]
        if stream and norm["stream"] and norm["stream"].casefold() != stream.casefold():
            continue

        yr_name = div.academic_year.name
        div_id_to_meta[div.id] = (div_label, yr_name)

        if div.class_teacher and div.class_teacher.name:
            class_teachers_by_div[div_label][yr_name] = div.class_teacher.name

    # 3. Fetch Subject Teachers mapped to those divisions (matching teacher_profile.py)
    subj_teachers_by_div = defaultdict(lambda: defaultdict(set))
    if div_id_to_meta:
        subjects_qs = (
            Subject.objects.filter(
                Q(school_id=school_id) | Q(school__isnull=True),
                division_id__in=div_id_to_meta.keys(),
                teacher__school_id=school_id,
                teacher__is_delete="N",
            )
            .values_list("division_id", "teacher__name", "subject_master__name")
        )
        for division_id, teacher_name, subject_name in subjects_qs:
            if teacher_name and division_id in div_id_to_meta:
                div_label, yr_name = div_id_to_meta[division_id]
                sub_tag = f" ({subject_name})" if subject_name else ""
                subj_teachers_by_div[div_label][yr_name].add(f"{teacher_name}{sub_tag}")

    marks_lookup = {m["division"]: m for m in division_marks}
    all_divs = sorted(
        set(marks_lookup.keys())
        | set(behaviour_by_div.keys())
        | set(class_teachers_by_div.keys())
        | set(subj_teachers_by_div.keys())
    )

    divisions_payload = []
    for d in all_divs:
        m = marks_lookup.get(d, {})
        yr_teacher_lines = []

        for yr in five_years:
            ct = class_teachers_by_div[d].get(yr)
            st_list = sorted(subj_teachers_by_div[d].get(yr, []), key=str.casefold)
            parts = []
            if ct:
                parts.append(f"Class Teacher: <strong>{ct}</strong>")
            if st_list:
                parts.append(f"Subjects: {', '.join(st_list)}")
            if parts:
                yr_teacher_lines.append(f"{yr} ({' | '.join(parts)})")

        divisions_payload.append({
            "division": d,
            "current_year_rank": m.get("rank"),
            "current_year_avg_pct": m.get("avg"),
            "student_count": m.get("n"),
            "high_scorers_75_plus": m.get("high"),
            "below_pass_35": m.get("low"),
            "five_year_behaviour": behaviour_by_div.get(d, []),
            "assigned_teachers_history": yr_teacher_lines,
        })

        divisions_payload.sort(
        key=lambda item: (
            item["current_year_avg_pct"] is None,
            -(item["current_year_avg_pct"] if isinstance(item["current_year_avg_pct"], (int, float)) else -1),
            str(item["division"]),
        )
    )

    return {
        "school_id": school_id,
        "class_name": class_name,
        "selected_academic_year": selected_year_name,
        "evaluated_5_year_window": five_years,
        "divisions": divisions_payload,
    }


def _generate_gemini_points(context_data: dict) -> list[dict]:
    """
    Generates point-wise structured bullets per division covering:
    1. 5-Year Behaviour & Homework Trend
    2. Academic Marks & Behaviour Impact
    3. Assigned Class & Subject Teachers
    """
    divisions = context_data.get("divisions", [])
    if not divisions:
        return []

    points = []

    valid_avgs = [
        d["current_year_avg_pct"]
        for d in divisions
        if isinstance(d.get("current_year_avg_pct"), (int, float))
    ]
    class_avg = round(sum(valid_avgs) / len(valid_avgs), 1) if valid_avgs else None
    top_div = min(
        (d for d in divisions if d.get("current_year_rank") is not None),
        key=lambda x: x["current_year_rank"],
        default=None,
    )

    # 1. Cross-Division Benchmark Point
    if top_div and class_avg is not None and len(divisions) > 1:
        lowest_div = max(
            (d for d in divisions if d.get("current_year_rank") is not None),
            key=lambda x: x["current_year_rank"],
        )
        spread = round(top_div["current_year_avg_pct"] - lowest_div["current_year_avg_pct"], 1)
        points.append({
            "tag": f"Class {context_data['class_name']} • Cross-Division Comparison",
            "badge": "neutral",
            "bullets": [
                f"<strong>Top Performer:</strong> Division {top_div['division']} leads at <strong>{top_div['current_year_avg_pct']}%</strong> (Class Average: <strong>{class_avg}%</strong>).",
                f"<strong>Performance Spread:</strong> <strong>{spread}%</strong> gap between Division {top_div['division']} and Division {lowest_div['division']} ({lowest_div['current_year_avg_pct']}%).",
            ],
        })

    # 2. Division-by-Division Point-Wise Breakdown
    for div in divisions:
        d_name = div["division"]
        avg = div.get("current_year_avg_pct")
        rank = div.get("current_year_rank")
        beh_records = div.get("five_year_behaviour", [])
        teacher_lines = div.get("assigned_teachers_history", [])

        neg_years = [b["year"] for b in beh_records if b["sentiment"] == "negative"]
        pos_years = [b["year"] for b in beh_records if b["sentiment"] == "positive"]
        latest_beh = beh_records[-1]["description"] if beh_records else "No behaviour feedback logged."

        total_logs = len(beh_records)
        if total_logs == 0:
            beh_bullet = "<strong>5-Yr Behaviour:</strong> No behaviour records logged across the 5-year window."
            predominantly_negative = False
        elif len(neg_years) > len(pos_years):
            beh_bullet = (
                f"<strong>5-Yr Behaviour:</strong> Negative/notorious conduct or homework gaps in "
                f"<strong>{len(neg_years)} of {total_logs}</strong> years ({', '.join(neg_years)}). "
                f"Latest: <em>\"{latest_beh}\"</em>"
            )
            predominantly_negative = True
        elif len(pos_years) > 0 and len(neg_years) == 0:
            beh_bullet = (
                f"<strong>5-Yr Behaviour:</strong> Consistently disciplined with strong homework completion across all "
                f"<strong>{total_logs}</strong> years. Latest: <em>\"{latest_beh}\"</em>"
            )
            predominantly_negative = False
        else:
            beh_bullet = (
                f"<strong>5-Yr Behaviour:</strong> Mixed conduct ({len(pos_years)} positive vs. {len(neg_years)} negative years). "
                f"Latest: <em>\"{latest_beh}\"</em>"
            )
            predominantly_negative = len(neg_years) >= 2

        has_marks = isinstance(avg, (int, float)) and class_avg is not None
        is_low_marks = has_marks and (avg < class_avg or avg < 60)

        if has_marks:
            diff = round(avg - class_avg, 1)
            diff_label = f"+{diff}%" if diff >= 0 else f"{diff}%"

            if predominantly_negative and is_low_marks:
                impact_bullet = (
                    f"<strong>Academic Impact (Negative):</strong> Behavioural issues and missed homework correlate with lower marks "
                    f"(<strong>{avg}%</strong>, {diff_label} vs. class avg, Rank #{rank})."
                )
                badge = "warn"
            elif predominantly_negative and not is_low_marks:
                impact_bullet = (
                    f"<strong>Academic Impact (Resilient):</strong> Despite negative behaviour remarks, students scored above peers "
                    f"(<strong>{avg}%</strong>, {diff_label} vs. class avg, Rank #{rank})."
                )
                badge = "neutral"
            elif not predominantly_negative and is_low_marks:
                impact_bullet = (
                    f"<strong>Academic Impact (Subject Gap):</strong> Discipline is steady, indicating lower marks "
                    f"(<strong>{avg}%</strong>, {diff_label} vs. class avg, Rank #{rank}) stem from academic gaps rather than behaviour."
                )
                badge = "warn"
            else:
                impact_bullet = (
                    f"<strong>Academic Impact (Positive):</strong> Strong discipline and homework habits aligned with high marks "
                    f"(<strong>{avg}%</strong>, {diff_label} vs. class avg, Rank #{rank})."
                )
                badge = "good"
        else:
            impact_bullet = "<strong>Academic Impact:</strong> No exam marks recorded for the selected academic year."
            badge = "warn" if predominantly_negative else "neutral"

        div_bullets = [beh_bullet, impact_bullet]

        rank_badge = f"Rank #{rank} • {avg}%" if rank and avg is not None else "No Marks"
        points.append({
            "tag": f"Division {d_name} ({rank_badge})",
            "badge": badge,
            "bullets": div_bullets,
        })

    return points