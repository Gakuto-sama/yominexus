"""Volume boundaries and optional chapter rules, independent of persistence."""
import hashlib
import json
import re

from volume_workflow import number


def label(value):
    n = number(value)
    return format(n.normalize(), 'f') if n is not None else None


def ready_to_assemble(row, approved, policy_accepted):
    """Same decision for the queue, status message and administration form."""
    chapters = row.get('chapters') or []
    return bool(chapters and len(row.get('units', [])) == len(chapters)
                and not any(row.get(k) for k in ('unit_review','conflicts','missing','unknown_contents'))
                and (approved or row.get('auto_ready') or policy_accepted))


def published_contents_match(saved, row):
    """Retired files are not missing. Keep explicitly recorded optional omissions."""
    if not saved or saved.get('missing_chapters'):
        return False
    expected = row.get('chapters') or []
    omitted = set(saved.get('omitted_fractions') or [])
    if not all(number(n) is not None and number(n) % 1 for n in omitted):
        return False
    return bool(saved.get('chapters') and saved['chapters'] == [n for n in expected if n not in omitted])


def separate_extras(row, reference, extras, enabled):
    """Leave internal decimal chapters standalone for an explicit, continuous table."""
    if (not enabled or row.get('gaps') or row.get('unnumbered_extra')
            or reference.get('name') != 'Wikipédia' or reference.get('origin') != 'chapter_table'):
        return False
    chapters = row['chapters']
    if len(chapters) < 2 or not all(str(n).isdecimal() for n in chapters):
        return False
    start = int(chapters[0])
    return (all(int(n) == start + i for i, n in enumerate(chapters))
            and all(start < number(n) < int(chapters[-1]) and number(n) % 1 for n in extras))


def associate_numberless_bonus(row, entries, chosen, assigned, allow_inference=False):
    """Resolve one listed extra with explicit evidence or the opted-in half chapter rule."""
    if row.get('unnumbered_extra') != 1 or row.get('conflicts'):
        return False
    principal = [chosen.get(n) for n in row['chapters']]
    if not principal or any(not entry for entry in principal):
        return False
    sources = {entry['manga_id'] for entry in principal}
    if len(sources) != 1:
        return False
    position = row.get('bonus_position')
    if allow_inference and position and 0 < position <= len(principal):
        base = number(row['chapters'][position-1])
        candidates = [n for n in entries if base < number(n) < base + 1]
        if base == int(base) and len(candidates) == 1:
            n = candidates[0]
            entry = chosen.get(n)
            if (n not in assigned and number(n) == base + number('0.5') and entry
                    and entries[n] == [entry] and entry.get('manga_id') in sources
                    and entry.get('unit') and entry.get('hint') == row['volume']
                    and not entry.get('conflict') and not entry.get('volume_conflict')):
                row['chapters'] = row['chapters'][:position] + [n] + row['chapters'][position:]
                row.update(gaps=False, inferred_bonus=n)
                assigned.add(n)
                return True
    last = number(row['chapters'][-1])
    next_chapter = int(last) + 1
    kind = row.get('extra_kind', 'bonus')
    if kind == 'ambiguous':
        return False
    if kind in ('final', 'epilogue'):
        # Only a single trailing entry beyond the last listed chapter can be inferred.
        trailing = [n for n in entries if number(n) > last]
        if (not allow_inference or len(trailing) != 1 or any(number(n) > last for n in assigned)
                or last != int(last)):
            return False
        n = trailing[0]
        if len(entries[n]) != 1 or number(n) not in (last + number('0.5'), last + 1):
            return False
        entry = entries[n][0]
        if (entry.get('manga_id') not in sources or entry.get('hint') not in (None, row['volume'])
                or entry.get('volume_conflict') or entry.get('conflict') or not entry.get('unit')
                or chosen.get(n) != entry):
            return False
        name = entry.get('name','').strip()
        generic = re.fullmatch(r'(?:chapter|chapitre)\s+(\d+(?:[.,]\d+)?)(?:\s+ch\.\s*(\d+(?:[.,]\d+)?))?', name, re.I)
        if not ((generic and all(number(v) == number(n) for v in generic.groups() if v))
                or re.fullmatch(r'final chapter|last chapter|dernier chapitre|chapitre final|[eé]pilogue', name, re.I)):
            return False
        row.update(chapters=[*row['chapters'], n], gaps=False, inferred_bonus=n)
        assigned.add(n)
        return True
    matches, fallback = [], []
    for n, options in entries.items():
        if n in assigned or not last < number(n) < next_chapter:
            continue
        for entry in options:
            if entry['manga_id'] not in sources:
                continue
            name = entry.get('name', '')
            fallback.append((n, entry))
            if not re.search(r'\b(?:bonus|omake|special episode|special chapter|extra chapter|chapitre spécial|épisode spécial)\b', name, re.I):
                continue
            mentions = {label(match) for match in
                        re.findall(r'\b(?:tome|vol(?:ume)?)\.?\s*(\d{1,4})\b', name, re.I)}
            if entry.get('hint'):
                mentions.add(entry['hint'])
            if mentions == {row['volume']}:
                matches.append((n, entry))
    inferred = False
    if not matches and allow_inference and len(fallback) == 1:
        n, entry = fallback[0]
        generic = re.fullmatch(r'(?:chapter|chapitre)\s+(\d+[.,]\d+)(?:\s+ch\.\s*(\d+[.,]\d+))?',
                               entry.get('name', '').strip(), re.I)
        if (number(n) == last + number('0.5') and generic
                and all(number(value) == number(n) for value in generic.groups() if value)
                and entry.get('hint') in {None, row['volume']}):
            matches = fallback
            inferred = True
    if len(matches) != 1:
        return False
    n, entry = matches[0]
    if entry.get('conflict') or not entry.get('unit') or chosen.get(n) != entry:
        return False
    row['chapters'] = [*row['chapters'], n]
    row['gaps'] = False
    if inferred:
        row['inferred_bonus'] = n
    assigned.add(n)
    return True


def reliable_reference(row, rows, entries):
    """Only trust a fresh, complete mapping with unambiguous boundaries."""
    ref = row['reference']
    if (row['origin'] != 'reference' or not ref.get('id') or len(row['providers']) != 1
            or any(row.get(k) for k in ('missing', 'conflicts', 'unit_review', 'gaps',
                                        'bonus_unidentified', 'provider_hint_differences'))
            or not row['chapters'] or len(row['units']) != len(row['chapters'])):
        return False
    if ref.get('name') != 'MangaDex' or ref.get('origin') not in ('catalogue', 'titles'):
        return False
    from volume_workflow import EDITORIAL_CONTENTS
    official = EDITORIAL_CONTENTS.get(ref['id'], {}).get(row['volume'])
    if official:
        return tuple(row['chapters']) == official[2]
    return continuous_boundaries(row, rows, entries)


def continuous_boundaries(row, rows, entries):
    ref = row['reference']
    chapters = list(map(number, row['chapters']))
    v = number(row['volume'])
    if (v != int(v) or len(chapters) < 2 or chapters[0] < 1
            or any(n != int(n) or n != chapters[0] + i for i, n in enumerate(chapters))
            or any(chapters[0] <= number(n) <= chapters[-1] and n not in row['chapters'] for n in entries)):
        return False
    boundaries = {r['volume']: r['chapters'] for r in rows
                  if r['chapters'] and r.get('reference', ref) == ref and not r.get('conflicts')}
    previous = boundaries.get(str(int(v)-1))
    following = boundaries.get(str(int(v)+1))
    end_known = (number(following[0]) == chapters[-1] + 1 if following
                 else row.get('final_confirmed') and not any(number(n) > chapters[-1] for n in entries))
    return bool(end_known
                and (chapters[0] == 1 if v == 1 else previous and number(previous[-1]) == chapters[0]-1))


def unavailable_fraction(n, entries, chosen):
    return bool(number(n) % 1 and n not in chosen and all(
        e.get('downloaded') is False and not e.get('unit') and not e.get('conflict')
        for e in entries.get(n, [])))


def decimal_layout(row, rows, ref, entries, chosen):
    """Compare integer boundaries, preserving all explicitly mapped files."""
    from volume_workflow import EDITORIAL_CONTENTS
    if (ref.get('name') != 'MangaDex' or ref.get('origin') not in ('catalogue', 'titles')
            or not ref.get('id') or row['volume'] in EDITORIAL_CONTENTS.get(ref['id'], {})
            or row.get('gaps') or row.get('conflicts') or row.get('unnumbered_extra')):
        return None
    def core(r):
        return [n for n in r['chapters'] if not number(n) % 1]
    main = core(row)
    if (not main or row['chapters'][0] != main[0]
            or not any(r['volume'] == row['volume'] and r['chapters'] == row['chapters']
                       and r.get('reference', ref) == ref for r in rows)):
        return None
    nearby = [dict(r, chapters=core(r)) for r in rows
              if abs(number(r['volume']) - number(row['volume'])) <= 1
              and r['chapters'] and r['chapters'][0] in core(r)]
    if not continuous_boundaries(dict(row, reference=ref, chapters=main), nearby,
                                 {n for n in entries if not number(n) % 1}):
        return None
    omitted = [n for n in row['chapters'] if n not in chosen]
    if any(not unavailable_fraction(n, entries, chosen) for n in omitted):
        return None
    if len({chosen[n]['unit']['manga_id'] for n in row['chapters'] if n in chosen}) != 1:
        return None
    return omitted


def edition_option(plan, row):
    missing = row.get('missing', [])
    extras = row.get('unassigned_extras', [])
    if (not missing or row.get('approved') or row.get('conflicts') or row.get('unit_review')
            or row.get('provider_hint_differences') or row.get('unnumbered_extra')
            or row.get('reference', {}).get('name') != 'MangaDex'
            or set(missing).intersection(plan.get('downloaded_numbers', []))
            or any(number(n) == int(number(n)) for n in missing + extras)):
        return None
    kept = [n for n in row['chapters'] if n not in missing]
    integers = [number(n) for n in kept if number(n) == int(number(n))]
    if (not integers or any(b != a + 1 for a, b in zip(integers, integers[1:]))
            or kept != [u['number'] for u in row['units']]):
        return None
    signature = [row['fingerprint'], missing, extras, kept]
    return 'edition-' + hashlib.sha256(json.dumps(signature).encode()).hexdigest(), kept
