"""Compare explicit work identifiers; titles cannot establish work identity."""
import re
import uuid
import unicodedata
from urllib.parse import urlsplit


def mangadex_id(value):
    url = urlsplit(value or '')
    if url.hostname and url.hostname not in {'mangadex.org', 'www.mangadex.org'}:
        return None
    match = re.fullmatch(r'/(?:manga|title)/([0-9a-fA-F-]{36})(?:/[^/]*)?/?', url.path)
    if match:
        try:
            return str(uuid.UUID(match[1]))
        except ValueError:
            pass
    return None


def source_ids(service, graph, manga_ids):
    identities = set()
    for manga_id in sorted(set(manga_ids)):
        data = graph(service, 'query WorkIdentity($id:Int!){manga(id:$id){url source{name}}}', {'id': manga_id})
        manga = data.get('manga') or {}
        url = manga.get('url') or ''
        # Relative UUID paths are meaningful only in the MangaDex extension.
        if not urlsplit(url).hostname and (manga.get('source') or {}).get('name', '').casefold() != 'mangadex':
            continue
        identity = mangadex_id(url)
        if identity:
            identities.add(identity)
    return identities


def validate(identities, reference=None):
    if len(identities) > 1:
        raise ValueError('Identités MangaDex contradictoires entre les sources : association manuelle nécessaire.')
    if identities and reference and reference not in identities:
        raise ValueError('La référence MangaDex désigne une autre œuvre que la source téléchargée. Corrigez l’association du catalogue avant assemblage ou enrichissement.')


# Suffixes are search hints only. Never change the storage or association key.
_EDITION = re.compile(
    r'(?P<base>.+?)(?:\s*[-–—:]\s*|\s*[\[(]\s*|\s+)'
    r'(?P<edition>(?:[ée]dition\s+)?(?:originale|perfect|deluxe|collector|kanzenban)'
    r'(?:\s+[ée]dition)?)\s*[\])]?$',
    re.I,
)


def split_edition(title):
    match = _EDITION.fullmatch(title.strip())
    if not match:
        return title, ''
    base, edition = match.group('base').strip(), match.group('edition')
    if not base or (edition.casefold() in {'perfect', 'originale'}
                    and not re.search(r'[-–—:(\[]\s*' + re.escape(edition), title, re.I)):
        return title, ''
    return base, edition


def title_key(title):
    # Keep letters and numbers in every script, including Japanese and Korean.
    value = unicodedata.normalize('NFKC', title).casefold()
    return ''.join(ch for ch in value if ch.isalnum())


def colored(title):
    return bool(re.search(r'\b(?:(?:official|full)\s+colou?r(?:ed)?|colou?red)\b|\bcoloris[ée]e?\b',
                          title, re.I))


def compatible_variant(attrs, title):
    primary = list(attrs.get('title', {}).values())
    if any(colored(t) for t in primary) != colored(title):
        return False
    for marker in (r'\bdoujinshi\b', r'\bpromo\b', r'\bantholog(?:y|ie)\b'):
        if any(re.search(marker, t, re.I) for t in primary) and not re.search(marker, title, re.I):
            return False
    return True


def matches_mangadex_title(request, provider_id, title):
    """An ID is required independently. Never pick a search result by title alone."""
    identifier = str(uuid.UUID(provider_id))
    data = request({'url':'https://api.mangadex.org', 'mode':'none'},
                   'manga/' + identifier, timeout=8)['data']
    if data['id'] != identifier or data.get('type') != 'manga':
        return False
    attrs = data['attributes']
    if not compatible_variant(attrs, title):
        return False
    expected = {title_key(title), title_key(split_edition(title)[0])} - {''}
    def romanized(value):
        return title_key(re.sub(r'(?<=\s)wo(?=\s)', 'o', value, flags=re.I))
    for group in [attrs['title'], *(attrs.get('altTitles') or [])]:
        if not isinstance(group, dict):
            continue
        for language, value in group.items():
            if not isinstance(value, str):
                continue
            if title_key(value) in expected:
                return True
            if (language == 'ja-ro' and len(value.split()) >= 4
                    and romanized(value) == romanized(split_edition(title)[0])):
                return True
    return False
