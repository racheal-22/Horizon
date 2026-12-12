"""Display a count with its share of an explicitly supplied population."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def count_with_share(count, total, *, display_count=None):
    shown = count if display_count is None else display_count
    try:
        if isinstance(count, bool) or isinstance(total, bool):
            return shown
        value, denominator = Decimal(str(count)), Decimal(str(total))
        if not (value.is_finite() and denominator.is_finite() and 0 <= value <= denominator and denominator > 0
                and value == value.to_integral_value() and denominator == denominator.to_integral_value()):
            return shown
        share = (value * 100 / denominator).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        return f"{shown} ({format(share.normalize(), 'f')}%)"
    except (InvalidOperation, ValueError):
        return shown
