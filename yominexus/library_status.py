"""Account-scoped Jellyfin presence: explicit provenance, never title-only proof."""
from i18n import literal as _l
import json
from urllib.parse import urlencode


def attach(items, settings, account, token, request, scopes=None):
    service = settings.get('jellyfin', {})
    if not token or not service.get('url'):
        return
    scopes = scopes or {}
    for item in items:
        manga = item.get('manga_id', item.get('id'))
        try:
            query = urlencode({'userId': account['Id'], 'recursive': 'true', 'includeItemTypes': 'Book',
                               'searchTerm': item['title'], 'fields': 'ProviderIds', 'limit': 200})
            data = request(service, 'Items?' + query, jellyfin_token=token)
            matches, covered = [], set()
            for book in data.get('Items', []):
                providers = {k.lower(): str(v) for k,v in book.get('ProviderIds', {}).items()}
                # Never combine a server from one metadata generation with chapters from another.
                prefix = 'yominexus' if any(k in providers for k in ('yominexusserver', 'yominexuschapters')) else 'mangamanager'
                if providers.get(prefix + 'server') != settings.get('suwayomi', {}).get('url'):
                    continue
                if providers.get('suwayomimangaid') != str(manga) or book.get('Type') != 'Book' or book.get('IsFolder'):
                    continue
                ids = json.loads(providers.get(prefix + 'chapters', '[]'))
                if not isinstance(ids, list) or any(type(n) is not int for n in ids):
                    continue
                covered.update(ids); matches.append(book)
            if matches:
                expected = set(scopes.get(item.get('id'), []))
                complete = bool(expected) and expected <= covered
                item['library'] = {'id': matches[0]['Id'], 'complete': complete, 'label': _l('Lire dans Jellyfin') if complete else _l('Voir dans Jellyfin')}
                if complete:
                    item['status'] = _l('Disponible dans Jellyfin')
        except (OSError, ValueError, KeyError, TypeError):
            continue
