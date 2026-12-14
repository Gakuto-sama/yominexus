"""Catalogue lookups and reading order for published volumes."""
import uuid
from decimal import Decimal
from i18n import literal as _l


def indexed_mangadex_id(settings, request, series_id):
    from urllib.parse import urlsplit

    series = request(settings['komga'], 'api/v1/series/' + series_id)
    if series.get('libraryId') != settings['assembly']['komga_library']:
        return ''
    ids = set()
    for link in series.get('metadata', {}).get('links', []):
        url = urlsplit(link.get('url', ''))
        if url.scheme not in {'http', 'https'} or url.hostname not in {'mangadex.org', 'www.mangadex.org'}:
            continue
        parts = url.path.strip('/').split('/')
        if len(parts) not in {2, 3} or parts[0] != 'title':
            continue
        try:
            ids.add(str(uuid.UUID(parts[1])))
        except ValueError:
            continue
    return next(iter(ids)) if len(ids) == 1 else ''


def jellyfin_volume_term(settings, request):
    # Explicit Manager choice wins; older installations keep their library setting.
    if settings.get('ui_language') in {'en', 'fr'}:
        return 'Volume' if settings['ui_language'] == 'en' else 'Tome'
    jellyfin = settings['jellyfin']
    library_id = settings.get('assembly', {}).get('jellyfin_library')
    try:
        libraries = request(jellyfin, 'Library/VirtualFolders', jellyfin_token=jellyfin['secret'])
        language = next((entry.get('LibraryOptions', {}).get('PreferredMetadataLanguage')
                         for entry in libraries if entry.get('ItemId') == library_id), '') or ''
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        language = ''
    return 'Volume' if language.lower().replace('_', '-').split('-')[0] == 'en' else 'Tome'


def reading_sort(number, label, tome=False):
    number = Decimal(str(number))
    if not number.is_finite() or number < 0:
        raise ValueError(_l('Position de lecture invalide.'))
    return f'{number:020.8f} ' + ('0 ' if tome else '1 ') + label
