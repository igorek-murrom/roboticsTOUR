from math import isfinite


def guess_turn(left_mm, right_mm, ratio=2.0):
    """Suggest the side with more clearance, or return None for inconclusive readings."""
    if not isfinite(ratio) or ratio <= 1:
        raise ValueError("ratio must be finite and greater than 1")
    if any(value is None or not isfinite(value) or value <= 0 for value in (left_mm, right_mm)):
        return None
    if right_mm >= left_mm * ratio:
        return "right"
    if left_mm >= right_mm * ratio:
        return "left"
    return None
