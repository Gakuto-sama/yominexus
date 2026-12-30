"""Conservative Wikipedia chapter tables, cached locally; never approves assembly."""
import i18n
import json
import re
import time
import threading
import unicodedata
from decimal import Decimal
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlencode, quote, unquote, urlsplit
from urllib.request import Request, urlopen

LOCK = threading.Lock()
WORK_ALIASES = {'grapplerbaki': 'Baki the Grappler'}


def canonical(text):
    normalized = unicodedata.normalize('NFKC', text).casefold().replace('×', 'x')
    return ''.join(c for c in normalized if c.isalnum())


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.depth, self.ordered = [], None, 0, []
        self.list_item = None
        self.list_number, self.paragraph, self.skip = None, None, 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in {'style','script','sup'}:
            self.skip += 1
        if tag == 'tr':
            if self.row is None:
                self.row = {'text': [], 'numbers': [], 'explicit': [], 'titles':{}, 'paragraphs':[], 'has_list':False, 'unnumbered_extra':0}
            self.depth += 1
        if self.row is not None:
            if tag in {'ul','ol'}:
                self.row['has_list']=True
            if tag == 'ol':
                self.ordered.append(int(attrs.get('start', '1')))
            if tag == 'li' and 'mw-empty-elt' in (attrs.get('class') or '').split():
                return
            if tag == 'li' and len(self.ordered) == 1:
                value = int(attrs.get('value', self.ordered[-1]))
                self.row['numbers'].append(value)
                self.ordered[-1] = value + 1
                self.list_item, self.list_number = [], value
            elif tag == 'li' and not self.ordered:
                self.list_item = []
                self.list_number = None
            if tag == 'p' and self.list_item is None:
                self.paragraph = []

    def handle_endtag(self, tag):
        if tag in {'style','script','sup'} and self.skip:
            self.skip -= 1
        if tag == 'li' and self.list_item is not None:
            text = ' '.join(''.join(self.list_item).split())
            interval = re.fullmatch(r'(?:Chapters?\s+|Missions?\s*:\s*)(\d{1,4})\s*[–−-]\s*(\d{1,4})', text, re.I)
            if interval and self.row is not None and not self.ordered:
                first,last=map(int,interval.groups())
                if last<first or last-first>=250:
                    raise ValueError('Intervalle de chapitres Wikipédia invalide.')
                self.row['explicit'].extend(range(first,last+1))
            chapter = re.fullmatch(r'["“]?Chapter\s+(\d{1,4}(?:[.,]\d{1,3})?)["”]?(?:\s*\+\s*(Omake|Bonus))?', text, re.I)
            if chapter and self.row is not None and not self.ordered:
                self.row['explicit'].append(Decimal(chapter[1].replace(',', '.')))
                self.row['unnumbered_extra'] += bool(chapter[2])
            if self.row is not None and not self.ordered and not chapter:
                marker = re.match(
                    r'^["“«]?\s*(final chapter|last chapter|dernier chapitre|chapitre final|'
                    r'special (?:episode|chapter)|(?:épisode|chapitre) spécial|bonus(?: chapter)?|'
                    r'omake|extra chapter|epilogue|épilogue)(?=["”».:\s(]|$)', text, re.I)
                if marker and re.match(r'^\s*(?:$|[."”»:（(–—-])', text[marker.end():]):
                    kind = marker[1].casefold()
                    self.row['unnumbered_extra'] += 1
                    self.row['extra_kind'] = ('final' if kind in (
                        'final chapter','last chapter','dernier chapitre','chapitre final')
                        else 'epilogue' if kind in ('epilogue','épilogue') else 'bonus')
                    self.row['extra_position'] = len(self.row['explicit'])
            match = re.match(r'^\s*(\d{1,4})\.\s*["“]', text)
            if not match and self.row is not None and not self.ordered:
                heading = ' '.join(' '.join(self.row['text']).split())
                if re.match(r'^Liste des chapitres\s*:', heading, re.I):
                    match = re.match(r'^Chapitre\s+(\d{1,4})\s*:\s*\S', text, re.I) or re.match(r'^(\d{1,4})\.\s+\S', text)
            if match and self.row is not None:
                self.row['explicit'].append(int(match[1]))
                self.list_number = int(match[1])
                text = re.sub(r'^(?:Chapitre\s+\d+\s*:|\d+\.)\s*','',text,flags=re.I)
            if self.list_number is not None and self.row is not None:
                title = text.split(' (',1)[0].strip('"“” ')
                if title:
                    self.row['titles'][str(self.list_number)] = title[:300]
            self.list_item = None
            self.list_number = None
        if tag == 'p' and self.paragraph is not None:
            text = ' '.join(''.join(self.paragraph).split())
            if len(text) >= 80 and self.row is not None:
                self.row['paragraphs'].append(text)
            self.paragraph = None
        if tag == 'ol' and self.ordered:
            self.ordered.pop()
        if tag == 'tr' and self.row is not None:
            self.depth -= 1
            if not self.depth:
                self.rows.append(self.row)
                self.row, self.ordered = None, []

    def handle_data(self, data):
        if self.skip:
            return
        if self.row is not None:
            self.row['text'].append(data)
            if self.list_item is not None:
                self.list_item.append(data)
            if self.paragraph is not None:
                self.paragraph.append(data)


def parse(document):
    parser = Tables()
    parser.feed(document)
    result, current = [], None
    for row in parser.rows:
        text = ' '.join(row['text']).strip()
        header = re.match(r'^(\d{1,3})(?:\s|$)', text)
        if header and re.search(r'97[89][\s-]', text):
            # A second edition is a separate table, never concatenate its numbering.
            volume = str(int(header[1]))
            if volume == '1' and result:
                break
            current = volume
        numbers = row['numbers'] or row['explicit']
        if current and numbers:
            main = [int(n) for n in numbers if n == int(n)]
            if (not main or len(numbers) > 250 or numbers != sorted(set(numbers)) or numbers[0] != main[0]
                    or main != list(range(main[0], main[-1] + 1))):
                raise ValueError('Table Wikipédia ambiguë : liste des chapitres à vérifier.')
            result.append({'volume':current, 'chapters':[format(Decimal(n).normalize(), 'f') for n in numbers],
                           'origin':'reference', 'closed':False, 'conflicts':[], 'gaps':bool(row['unnumbered_extra']),
                           'unnumbered_extra':row['unnumbered_extra'],
                           'chapter_titles':row['titles'], 'summary':'\n\n'.join(row['paragraphs'])[:5000], 'summary_language':'en'})
            if row.get('extra_kind'):
                result[-1]['extra_kind'] = (row['extra_kind'] if row['extra_position'] == len(numbers)
                                            and not row['numbers'] else 'ambiguous')
                if (row['extra_kind'] == 'bonus' and not row['numbers']
                        and row['unnumbered_extra'] == 1 and 0 < row['extra_position'] <= len(numbers)):
                    result[-1]['bonus_position'] = row['extra_position']
            current = None
        elif current is None and result and not header and row['paragraphs']:
            result[-1]['summary'] = '\n\n'.join(filter(None,[result[-1].get('summary',''),*row['paragraphs']]))[:5000]
        elif current is None and result and not header and not row['has_list'] and len(text.split()) >= 30:
            result[-1]['summary'] = '\n\n'.join(filter(None,[result[-1].get('summary',''),text]))[:5000]
    if not result or result[0]['volume'] != '1' or result[0]['chapters'][0] != '1':
        raise ValueError('Aucune table complète de chapitres reconnue sur Wikipédia.')
    for previous, row in zip(result, result[1:]):
        if int(row['volume']) != int(previous['volume']) + 1 or int(row['chapters'][0]) != int(Decimal(previous['chapters'][-1])) + 1:
            raise ValueError('Découpage Wikipédia discontinu : vérification manuelle nécessaire.')
    return result


def manga_section(sections, titles):
    """Select an exact work within the Manga branch of a multi-work page."""
    titles = {canonical(title) for title in titles}
    parents, matches, top_level = [], [], []
    manga_headings = {'manga', 'mangaadaptation', 'mangaadaptations'}
    has_novels = False
    has_manga = False
    for section in sections:
        level = int(section['level'])
        heading = canonical(unescape(re.sub(r'<[^>]+>', '', section['line'])))
        has_novels |= heading in {'novel', 'novels', 'lightnovel', 'lightnovels'}
        has_manga |= heading in manga_headings
        while parents and parents[-1][0] >= level:
            parents.pop()
        if heading in titles and any(parent in manga_headings for _, parent in parents):
            matches.append(section)
        if heading in titles and not parents:
            top_level.append(section)
        parents.append((level, heading))
    if len(matches) > 1 or (not matches and has_manga and has_novels):
        raise ValueError('Plusieurs œuvres sur Wikipédia : section manga exacte introuvable ou ambiguë.')
    return matches[0] if matches else top_level[0] if len(top_level) == 1 else None


def fetch(params, language='en'):
    host = {'fr': 'fr.wikipedia.org', 'en': 'en.wikipedia.org'}[language]
    url = 'https://' + host + '/w/api.php?' + urlencode({'format':'json', **params})
    req = Request(url, headers={'User-Agent':'YomiNexus/0.2 (personal manga library; chapter reference lookup)'})
    with urlopen(req, timeout=15) as response:
        # Refuse redirects away from Wikimedia's API.
        from urllib.parse import urlsplit
        if urlsplit(response.url).hostname != host or urlsplit(response.url).scheme != 'https':
            raise ValueError('Redirection Wikipédia inattendue.')
        body = response.read(4 * 1024 * 1024 + 1)
        if len(body) > 4 * 1024 * 1024:
            raise ValueError('Table Wikipédia trop volumineuse.')
        return json.loads(body)


def article_name(identity, language):
    pages = set()
    for link in identity.get('links', []):
        url = urlsplit(link.get('url', ''))
        if url.hostname == language + '.wikipedia.org' and url.path.startswith('/wiki/'):
            pages.add(unquote(url.path[6:]).replace('_', ' '))
    return next(iter(pages)) if len(pages) == 1 else ''


# Cross-references identify a work and section, never hard-code chapter ranges.
MANGA_SECTIONS = {
    'bd6d0982-0091-4945-ad70-c028ed3c0917': (15499446, 'Mushoku Tensei', 'Jobless Reincarnation'),
}


def manga_subsection(title, identity):
    match = MANGA_SECTIONS.get(identity.get('mangadex'))
    if not match:
        return None
    page_id, work, subtitle = match
    if canonical(title) not in {canonical(work), canonical(work + ': ' + subtitle)}:
        return None
    page = fetch(dict(action='parse', pageid=page_id, prop='sections'), 'fr')['parse']
    if page['pageid'] != page_id or page['title'] != 'Liste des chapitres de ' + work:
        return None
    parent, candidates = '', []
    for section in page['sections']:
        heading = canonical(unescape(re.sub(r'<[^>]+>', '', section['line'])))
        level = int(section['level'])
        if level <= 2:
            parent = heading
        elif level == 3 and parent == 'listedesmangas' and heading == canonical(work):
            candidates.append(section)
    if len(candidates) != 1:
        return None
    section = candidates[0]
    data = fetch(dict(action='parse', pageid=page_id, section=section['index'], prop='text'), 'fr')['parse']
    if data['pageid'] != page_id or data['title'] != page['title']:
        return None
    rows = parse(data['text']['*'])
    for row in rows:
        row['summary_language'] = 'fr'
    ref = dict(id='wikipedia:fr:' + str(page_id), name='Wikipédia', language='fr',
               origin='chapter_table', matched_title=title,
               url='https://fr.wikipedia.org/wiki/' + quote(page['title'].replace(' ', '_'))
                   + '#' + quote(section['anchor']))
    return dict(rows=rows, reference=ref, detail='Sommaires Wikipédia récupérés ; édition et numérotation à valider.')


def article(title, identity, lang):
    if lang == 'fr':
        selected = manga_subsection(title, identity)
        if selected:
            return selected
    # Only use exact manga pages or catalogue links confirmed by a translated title.
    linked = article_name(identity, lang)
    names = [title + ' (manga)', title]
    if lang == 'fr':
        names += ['Liste des chapitres de ' + title, 'Liste des volumes de ' + title]
    if linked:
        names.append(linked)
    names = list(dict.fromkeys(n for n in names if not re.search(r'[|:#]', n)))
    if not names:
        return None
    response = fetch({'action':'query', 'titles':'|'.join(names), 'prop':'langlinks',
                      'lllang':'en' if lang == 'fr' else 'fr'}, lang)
    pages = [p for p in response['query'].get('pages', {}).values()
             if p.get('ns') == 0 and p.get('pageid') and p.get('title') in names]
    matches = []
    for page in pages:
        name = page['title']
        if name not in (title, title + ' (manga)', 'Liste des chapitres de ' + title, 'Liste des volumes de ' + title):
            if not any(canonical(x.get('*','').removesuffix(' (manga)')) == canonical(title)
                       for x in page.get('langlinks', [])):
                continue
        if name == title and name != linked and any(p['title'] == title + ' (manga)' for p in pages):
            continue
        params = {'action':'parse','pageid':page['pageid'],'prop':'sections'}
        sections = fetch(params, lang)['parse']['sections']
        manga_section(sections, [title])
        choices = [sec for sec in sections if canonical(sec['line']) in
                   {'listedesvolumes','listedeschapitres','volumes','volumelist','chapterlist'}]
        if len(choices) != 1:
            continue
        if name == title and not any(canonical(sec['line']) == 'manga' for sec in sections):
            continue
        matches.append((page, choices[0]))
    if len(matches) > 1:
        raise ValueError('Plusieurs œuvres sur Wikipédia : section manga exacte introuvable ou ambiguë.')
    if not matches:
        return None
    page, section = matches[0]
    data = fetch({'action':'parse','pageid':page['pageid'],'section':section['index'],'prop':'text'}, lang)['parse']
    if data['title'] != page['title'] or data['pageid'] != page['pageid']:
        raise ValueError('La section Wikipédia appartient à une autre référence.')
    rows = parse(data['text']['*'])
    for row in rows:
        row['summary_language'] = lang
    url = 'https://' + lang + '.wikipedia.org/wiki/' + quote(data['title'].replace(' ','_'))
    if section.get('anchor'):
        url += '#' + quote(section['anchor'])
    prefix = 'wikipedia:fr:' if lang == 'fr' else 'wikipedia:'
    ref = dict(id=prefix+str(data['pageid']), name='Wikipédia', url=url, language=lang,
               origin='chapter_table', matched_title=data['title'].removesuffix(' (manga)'))
    return dict(rows=rows, reference=ref, detail='Sommaires Wikipédia récupérés ; édition et numérotation à valider.')


def contents(manager, item, identity=None):
    preferred = i18n.language(manager.settings)
    for lang in (preferred, 'en' if preferred == 'fr' else 'fr'):
        result = localized_contents(manager, item, identity, lang)
        if (lang == 'fr' and result[2].startswith('Plusieurs œuvres sur Wikipédia')
                and (identity or {}).get('mangadex') == 'a77742b1-befd-49a4-bff5-1ad4e6b0ef7b'
                and canonical(item['title']) == canonical('Chainsaw Man')):
            alternate = localized_contents(manager, item, identity, 'en')
            if alternate[1].get('id') == 'wikipedia:72111079' and alternate[1].get('origin') == 'chapter_table':
                return alternate
        if result[0] or not result[2].startswith(('Liste Wikipédia absente', 'Wikipédia indisponible', 'Aucune table complète')):
            return result
    return result


def localized_contents(manager, item, identity, lang):
    title = item['title']
    identity = identity or {}
    catalogue_titles = [name.strip() for name in [identity.get('title'), *(identity.get('alternate_titles') or [])]
                        if isinstance(name, str) and name.strip()]
    catalogue_titles = list(dict.fromkeys(catalogue_titles))[:8]
    key = 'wikipedia-contents:' + lang + ':' + canonical(title)
    linked = article_name(identity, lang)
    with LOCK:
        with manager.db() as db:
            saved = db.execute('SELECT payload FROM settings WHERE id=?',(key,)).fetchone()
        cached = json.loads(saved[0]) if saved else {}
        identity_id = identity.get('mangadex', '')
        if (cached.get('version') == 12 and cached.get('linked') == linked and cached.get('identity_id', '') == identity_id
                and cached.get('catalogue_titles') == catalogue_titles
                and cached.get('checked', 0) > time.time() - (604800 if cached.get('rows') else 21600)):
            return cached.get('rows',[]), cached.get('reference',{}), cached.get('detail','')
        try:
            def search(name):
                data=fetch({'action':'query','list':'search','srsearch':name+' chapters','srlimit':10})
                first_parts = [hit['title'] for hit in data.get('query', {}).get('search', [])
                               if hit['title'].startswith('List of ') and hit['title'].endswith(' chapters (Part I)')
                               and canonical(hit['title'][8:-len(' chapters (Part I)')]) == canonical(name)]
                if first_parts:
                    return first_parts
                return list(dict.fromkeys(hit['title'] for hit in data.get('query',{}).get('search',[])
                    if hit['title'].startswith('List of ') and hit['title'].endswith((' chapters',' volumes'))
                    and canonical(re.sub(r'^List of | (?:chapters|volumes)$','',hit['title']))==canonical(name)))
            matched_title=title
            candidates=search(title) if lang == 'en' else []
            tried = {' '.join(title.casefold().split())}

            def search_alternates(names):
                for alias in names:
                    query_key = ' '.join(alias.casefold().split())
                    if query_key in tried:
                        continue
                    if len(tried) >= 4:
                        break
                    tried.add(query_key)
                    matches = search(alias)
                    if matches:
                        return alias, matches
                return title, []

            if lang == 'en' and not candidates:
                # Komga's exact spelling can produce a different search result even when both titles normalize alike.
                matched_title, candidates = search_alternates(catalogue_titles)
            if lang == 'en' and not candidates and canonical(title) in WORK_ALIASES:
                matched_title, candidates = search_alternates([WORK_ALIASES[canonical(title)]])
            if lang == 'en' and not candidates and identity_id and len(tried) < 4:
                import volume_synopsis
                matched_title, candidates = search_alternates(
                    volume_synopsis.aliases(manager, {'provider_id': identity_id}, [title]))
            if len(candidates) > 1:
                raise ValueError('Plusieurs œuvres sur Wikipédia : section manga exacte introuvable ou ambiguë.')
            if not candidates:
                result = article(title, identity, lang)
                if not result:
                    raise ValueError('Liste Wikipédia absente ou identité ambiguë pour cette série.')
            else:
                if len(candidates) != 1:
                    raise ValueError('Liste Wikipédia absente ou identité ambiguë pour cette série.')
                params = {'action':'parse','page':candidates[0],'prop':'text|sections','redirects':1}
                data = fetch(params)['parse']
                if canonical(data['title']) != canonical(candidates[0]):
                    raise ValueError('La page Wikipédia redirige vers une autre référence.')
                section = manga_section(data.get('sections', []), [title, matched_title, *catalogue_titles])
                if section:
                    data = fetch({**params, 'prop':'text', 'section':section['index']})['parse']
                    if canonical(data['title']) != canonical(candidates[0]):
                        raise ValueError('La section Wikipédia appartient à une autre référence.')
                rows = parse(data['text']['*'])
                url = 'https://en.wikipedia.org/wiki/' + quote(data['title'].replace(' ','_'))
                if section and section.get('anchor'):
                    url += '#' + quote(section['anchor'])
                reference = {'id':'wikipedia:'+str(data['pageid']), 'name':'Wikipédia', 'language':'en', 'url':url, 'origin':'chapter_table','matched_title':matched_title}
                result = {'rows':rows,'reference':reference,'detail':'Sommaires Wikipédia récupérés ; édition et numérotation à valider.'}
        except (OSError, ValueError, KeyError, TypeError) as error:
            if (cached.get('rows') and cached.get('version') == 12 and cached.get('linked') == linked
                    and cached.get('identity_id') == identity_id and cached.get('catalogue_titles') == catalogue_titles):
                result = {'rows':cached['rows'],'reference':cached['reference'],'detail':'Wikipédia indisponible : sommaires précédemment enregistrés conservés.'}
            else:
                result = {'rows':[],'reference':{},'detail':str(error) if isinstance(error,ValueError) else 'Wikipédia indisponible ; autres références conservées.'}
        result['checked'], result['version'], result['identity_id'] = time.time(), 12, identity_id
        result['linked'] = linked
        result['catalogue_titles'] = catalogue_titles
        with manager.db() as db:
            db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(result)))
        return result['rows'],result['reference'],result['detail']
