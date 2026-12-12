"""Inference and presentation for comparisons of bounded school outcomes."""
from dataclasses import dataclass
from itertools import combinations
from math import comb, isfinite
from statistics import median


@dataclass(frozen=True)
class Comparison:
    title: str
    previous_label: str = ""
    current_label: str = ""
    previous: float | None = None
    current: float | None = None
    pairs: tuple = ()
    detail: str = ""
    descriptive: bool = False
    outcome: str = ""
    trend_changes: tuple = ()
    unit: str = "percentage"
    lower_is_better: bool = False


@dataclass(frozen=True)
class Evidence:
    probability: float | None
    median_change: float | None
    interval: tuple | None
    observations: int


def percentage(value):
    if isinstance(value, bool):
        return False
    try:
        return isfinite(value) and 0 <= value <= 100
    except (TypeError, ValueError):
        return False


def exact_sign_test(pairs, alpha=0.05):
    """Two-sided exact binomial sign test on independent matched units.

    Zero differences are omitted from the test. The order-statistic interval
    estimates the median difference and includes ties.
    """
    return sign_evidence((b - a for a, b in pairs if percentage(a) and percentage(b)), alpha)


def theil_sen_change(days, scores):
    """Median pairwise slope, expressed over the observed time span."""
    if (len(days) != len(scores) or len(days) < 2 or not all(map(percentage, scores))
            or not all(isfinite(day) for day in days) or any(b <= a for a, b in zip(days, days[1:]))):
        raise ValueError("Trend observations require valid scores on distinct dates in order.")
    slopes = [(scores[j] - scores[i]) / (days[j] - days[i])
              for i, j in combinations(range(len(days)), 2)]
    return median(slopes) * (days[-1] - days[0])


def sign_evidence(changes, alpha):
    differences = sorted(change for change in changes if isfinite(change))
    positive = sum(d > 1e-9 for d in differences)
    negative = sum(d < -1e-9 for d in differences)
    n = positive + negative
    if not differences:
        return Evidence(None, None, None, 0)
    size = len(differences)
    tail, mass, trim = 0, 1, 0
    while trim < size // 2 and (tail + mass) / (1 << size) <= alpha / 2:
        tail += mass
        trim += 1
        mass = mass * (size - trim + 1) // trim
    interval = (differences[trim - 1], differences[-trim]) if trim else None
    p = min(1, 2 * sum(comb(n, k) for k in range(min(positive, negative) + 1)) / (1 << n)) if n >= 6 else None
    return Evidence(p, median(differences), interval, n)


def interpretations(comparisons, alpha=0.05):
    """Apply Holm correction to the testable metrics in this report."""
    if not 0 < alpha < 1:
        raise ValueError("STATISTICAL_ALPHA must be between 0 and 1.")
    evidence = [
        Evidence(None, None, None, 0) if c.descriptive else
        sign_evidence(c.trend_changes, alpha) if c.trend_changes else exact_sign_test(c.pairs, alpha)
        for c in comparisons
    ]
    ranked = sorted(
        (result.probability, i) for i, result in enumerate(evidence)
        if result.probability is not None and not comparisons[i].descriptive
    )
    significant = set()
    for rank, (probability, index) in enumerate(ranked):
        if probability > alpha / (len(ranked) - rank):
            break
        significant.add(index)
    return [
        present(comparison, result, index in significant)
        for index, (comparison, result) in enumerate(zip(comparisons, evidence))
    ]


def present(comparison, evidence, significant):
    c = comparison
    values = []
    for label, value in ((c.previous_label, c.previous), (c.current_label, c.current)):
        if c.unit == "rank" and value is not None:
            values.append(f"{label} rank was {value}.")
        elif c.unit == "count" and type(value) is int and value >= 0:
            values.append(f"{label} recorded {value:,}.")
        elif percentage(value):
            values.append(f"{label} was {value:.1f}%.")
    delta = None
    if c.unit == "percentage" and percentage(c.previous) and percentage(c.current):
        delta = round(c.current - c.previous, 1)
        if delta:
            values.append(f"That is {abs(delta):g} percentage points {'higher' if delta > 0 else 'lower'}.")
        else:
            values.append("The displayed percentages were the same.")
    elif c.unit == "count" and c.previous is not None and c.current is not None:
        change = c.current - c.previous
        if change:
            relative = f" ({abs(change) / c.previous:.1%} {'higher' if change > 0 else 'lower'})" if c.previous > 0 else ""
            values.append(f"The count was {abs(change):,} {'higher' if change > 0 else 'lower'}{relative}.")
        else:
            values.append("The recorded counts were the same.")

    if c.unit == "rank" and c.previous is not None and c.current is not None and c.previous != c.current:
        change = c.previous - c.current
        values.append(f"That is a move {'up' if change > 0 else 'down'} by {abs(change)} {'place' if abs(change) == 1 else 'places'}.")

    if c.descriptive:
        valid = (all(type(value) is int and value >= (1 if c.unit == "rank" else 0)
                     for value in (c.previous, c.current))
                 if c.unit in {"count", "rank"} else all(map(percentage, (c.previous, c.current))))
        status = "" if valid else "Not applicable"
        outcome = c.outcome or "This indicator describes the selected records."
    elif evidence.probability is None or delta is None:
        status = "Insufficient data"
        outcome = c.outcome or "There are too few comparable records to tell whether the difference is reliable."
    elif significant and delta * evidence.median_change <= 0:
        status = "Insufficient data"
        outcome = "The overall percentage and the typical division moved in different directions or showed different patterns."
    elif significant:
        status = "Significant improvement" if (delta < 0 if c.lower_is_better else delta > 0) else "Significant decline"
        outcome = "The change was consistent enough across comparable divisions to be unlikely due to chance."
    else:
        status = "No statistically significant difference"
        outcome = "The available records did not show a clear difference across comparable divisions."

    return {"title": c.title, "status": status, "text": " ".join(filter(None, [*values, c.detail, outcome]))}
