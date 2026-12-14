"""Select explicit chapter variants within a single source."""
import re
from decimal import Decimal, InvalidOperation


def catalogue_number(chapter):
    try:
        number = Decimal(str(chapter.get('chapterNumber')).replace(',', '.'))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def preferred_chapter_ids(catalogue, selected):
    """Resolve explicit official/unofficial pairs within one source and selection."""
    wanted = set(selected)
    groups = {}
    for chapter in catalogue:
        if chapter['id'] not in wanted:
            continue
        n = catalogue_number(chapter)
        if n is not None and n > 0:
            groups.setdefault(n, []).append(chapter)
    for n, pair in groups.items():
        if len(pair) != 2:
            continue
        variants = {(c.get('scanlator') or '').strip().casefold(): c for c in pair}
        if set(variants) != {'official', 'unofficial'}:
            continue
        for c in pair:
            match = re.match(r'^(?:ch\.?|chapter|chapitre)\s*(\d+(?:[.,]\d+)?)(?=\s|$)', c.get('name') or '', re.I)
            if not match or Decimal(match[1].replace(',', '.')) != n:
                break
        else:
            wanted.discard(variants['unofficial']['id'])
    return [cid for cid in selected if cid in wanted]
