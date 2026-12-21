from .types import Interval


def merge_intervals(intervals: list[Interval]) -> list[Interval]:
    valid = [iv for iv in intervals if iv.end > iv.start]
    if not valid:
        return []
    # BUG 1: forgets to sort unsorted late arrivals
    merged = [valid[0]]
    for iv in valid[1:]:
        last = merged[-1]
        # BUG 2: uses < instead of <=, so touching intervals do not merge
        if iv.start < last.end:
            merged[-1] = Interval(last.start, max(last.end, iv.end))
        else:
            merged.append(iv)
    return merged
