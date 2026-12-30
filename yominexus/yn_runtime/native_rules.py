"""Classification only. A preview never authorizes publication."""
import hashlib
import json
import re
from decimal import Decimal

LONG_UNIT_PAGES = 120


def mixed_units(units):
    """Suggest a subset only. A page count never authorizes a native import."""
    long = sorted((n, pages) for n, pages in units if pages >= LONG_UNIT_PAGES)
    short = sorted((n, pages) for n, pages in units if 0 < pages < LONG_UNIT_PAGES)
    if not long or not short:
        return None
    numbers = [n for n, _ in long]
    tail = [n for n, _ in short]
    # Do not silently classify borderline, interleaved or discontinuous runs.
    if (numbers != list(range(numbers[0], numbers[0]+len(numbers))) or tail[0] <= numbers[-1]+1
            or max(p for _,p in short)*2 >= min(p for _,p in long)):
        return {'uncertain': True}
    return dict(first=numbers[0], last=numbers[-1], start=tail[0], end=tail[-1],
                count=len(numbers), rest=len(tail), minimum=min(p for _,p in long),
                maximum=max(p for _,p in short),
                token=hashlib.sha256(json.dumps(sorted(units)).encode()).hexdigest())


def manual_native_proposal(counts):
    """Allow explicit cover verification for one borderline book inside a run."""
    ordered = sorted(counts)
    short = [n for n, pages in ordered if pages < LONG_UNIT_PAGES]
    if (len(ordered) >= 5 and len(short) == 1 and 1 < short[0] < len(ordered)
            and [n for n, _ in ordered] == list(range(1, len(ordered)+1))
            and min(p for _, p in ordered) >= LONG_UNIT_PAGES * 0.9
            and max(p for _, p in ordered) <= 2 * min(p for _, p in ordered)):
        return None
    return mixed_units(counts)


def automatic_run(counts, previous):
    if not counts or len(counts) > 100 or len({n for n,_ in counts}) != len(counts):
        return False
    if any(n < 1 or n > 9999 or pages <= 0 for n,pages in counts):
        return False
    proposal = mixed_units(counts)
    if proposal and proposal.get('uncertain'):
        return False
    long = sorted((n,p) for n,p in counts if p >= LONG_UNIT_PAGES)
    if not long or (not previous and len(long) < 3):
        return False
    numbers = sorted(previous) + [n for n,_ in long]
    sizes = [p for _,p in long]
    return numbers == list(range(1,len(numbers)+1)) and max(sizes) <= 2 * min(sizes)



def explicit_native_proposal(entries):
    """Sub-unit indices can be synthetic. Only a standalone volume label is usable."""
    mapping, tail, sizes, evidence = {}, [], [], []
    for cid, value, filename, pages, stamp in entries:
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0 or pages <= 0:
            return None
        if number >= 1:
            if pages >= LONG_UNIT_PAGES:
                return None
            tail.append((number, pages))
        else:
            match = re.fullmatch(r'(?:Chapitre|Chapter) (0[.,]\d+) - (?:Vol\.?|Tome)\s*(\d{1,4})\.cbz',
                                 filename, re.I)
            if (not match or Decimal(match[1].replace(',', '.')) != number
                    or pages < LONG_UNIT_PAGES or cid in mapping):
                return None
            mapping[cid] = int(match[2])
            sizes.append(pages)
        evidence.append((cid, str(number), filename, pages, stamp))
    count = len(mapping)
    if (count < 2 or not tail or sorted(mapping.values()) != list(range(1, count+1))
            or min(tail)[0] <= count or max(p for _, p in tail)*2 >= min(sizes)):
        return None
    return dict(first=1, last=count, count=count, minimum=min(sizes), rest=len(tail),
                maximum=max(p for _, p in tail), start=str(min(tail)[0]), end=str(max(tail)[0]),
                mapping=mapping, filenames={cid: name for cid, _, name, _, _ in evidence if cid in mapping},
                token=hashlib.sha256(json.dumps(sorted(evidence)).encode()).hexdigest())
