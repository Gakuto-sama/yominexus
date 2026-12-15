"""Per-volume descriptions: book metadata, matching Wikipedia synopsis, factual contents."""
import re
import i18n
from html import unescape, escape
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation


def number(value):
    try:
        return format(Decimal(str(value)).normalize(),'f')
    except InvalidOperation:
        return ''


def chapter_title(raw):
    text = raw.replace("\\'", "'").strip()
    text = re.sub(r'^(?:Chapitre|Chapter)\s*\d+(?:[.,]\d+)?\s*(?:[-–:]\s*)?', '', text, flags=re.I)
    text = re.sub(r'^(?:Vol(?:ume)?\.?\s*\d+\s+)?Ch(?:apitre|apter)?\.?\s*\d+(?:[.,]\d+)?\s*', '', text, flags=re.I)
    return text.strip(' -–:')[:300]


class Cache:
    def __init__(self,database,settings=None):
        self.settings=settings or {}
        self.database=database

    @contextmanager
    def db(self):
        db=self.database()
        try:
            with db:yield db
        finally:db.close()


def wiki_volume(settings,database,recipe):
    if not settings.get('assembly',{}).get('wikipedia'):
        return {}, {}
    import wikipedia_contents
    try:
        rows,reference,_=wikipedia_contents.contents(Cache(database,settings),{'title':recipe.get('reading_series') or recipe['title']},{'mangadex':recipe.get('provider_id','')})
        row=next((r for r in rows if number(r['volume'])==number(recipe['volume']) and {number(n) for n in r['chapters']}=={number(n) for n in recipe['chapters']}),{})
        return row,reference
    except (OSError,ValueError,KeyError,TypeError):
        return {},{}


def normalized(text):
    return ' '.join(unescape(re.sub(r'<[^>]+>',' ',text or '')).split())


def local_titles(settings,graph,recipe,series_summaries=None):
    result={}
    catalogues={}
    for unit in recipe.get('source_units',[]):
        mid=unit.get('manga_id',recipe['manga_id'])
        if mid not in catalogues:
            try:
                manga=graph(settings['suwayomi'],'''query TomeTitles($id:Int!){manga(id:$id){description chapters{nodes{id name chapterNumber}}}}''',{'id':mid})['manga']
                catalogues[mid]=manga['chapters']['nodes']
                if series_summaries is not None and manga.get('description'):
                    series_summaries.append(manga['description'])
            except (OSError,ValueError,KeyError,TypeError):catalogues[mid]=[]
        matches=[c for c in catalogues[mid] if number(c['chapterNumber'])==number(unit['number']) and (not unit.get('chapter_id') or unit['chapter_id']==c['id'])]
        if len(matches)==1:
            title=chapter_title(matches[0].get('name',''))
            if title:result[number(unit['number'])]=title
    return result


def compose(recipe,result,provider_summary='',wiki=None,reference=None,titles=None):
    wiki,reference,titles=wiki or {},reference or {},titles or {}
    english=result.get('description_language')=='en'
    pieces=[]
    if provider_summary.strip():
        pieces.append(provider_summary.strip())
    elif wiki.get('summary'):
        pieces.append(('Summary\n' if english else 'Résumé\n')+wiki['summary'].strip())
        pieces.append(('Source: ' if english else 'Source : ')+reference.get('url','https://en.wikipedia.org')+(' — Wikipedia contributors, CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/).' if english else ' — contributeurs de Wikipédia, CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/).'))
    lines=[]
    for chapter in recipe['chapters']:
        n=number(chapter)
        title=titles.get(n)
        if not title:
            title=wiki.get('chapter_titles',{}).get(n)
        line=('Chapter ' if english else 'Chapitre ')+n+(' — '+title if title else '')
        lines.append(line)
    pieces.append(('Table of contents\n' if english else 'Sommaire\n')+'\n'.join(lines))
    selected=result.get('description_selected',{})
    if selected.get('source') in ('Google Books','Open Library') and selected.get('url'):
        pieces.append(('Synopsis source: ' if english else 'Source du résumé : ')+selected['source']+' — '+selected['url'])
    return '\n\n'.join(pieces)


def presentation(text):
    """Jellyfin collapses plain line breaks; use safe paragraphs and list items."""
    blocks=[]
    for block in text.split('\n\n'):
        lines=block.splitlines()
        if lines and lines[0] in ('Sommaire','Table of contents'):
            blocks.append('<p><strong>'+lines[0]+'</strong></p><ul>'+''.join('<li>'+escape(line)+'</li>' for line in lines[1:])+'</ul>')
        elif re.match(r'^Source ?:\shttps://(?:fr|en)\.wikipedia\.org/wiki/', block) and 'CC BY-SA 4.0' in block:
            english=block.startswith('Source: ')
            url=block.split(' — ',1)[0].removeprefix('Source : ').removeprefix('Source: ')
            blocks.append('<p><small><a href="'+escape(url,quote=True)+'">'+('Wikipedia' if english else 'Wikipédia')+'</a> · '+('contributors' if english else 'contributeurs')+' · <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a></small></p>')
        elif block.startswith(('Source du résumé : ','Synopsis source: ')):
            name,_,url=block.removeprefix('Source du résumé : ').removeprefix('Synopsis source: ').partition(' — ')
            from urllib.parse import urlsplit
            if urlsplit(url).scheme=='https' and urlsplit(url).hostname in {'openlibrary.org','books.google.com'}:
                logo=' <img src="https://books.google.com/googlebooks/images/poweredby.png" alt="Powered by Google">' if name=='Google Books' else ''
                blocks.append('<p><a href="'+escape(url,quote=True)+'">'+escape(name)+'</a>'+logo+'</p>')
            else:blocks.append('<p>'+escape(block)+'</p>')
        else:
            blocks.append('<p>'+'<br>'.join(escape(line) for line in lines)+'</p>')
    return ''.join(blocks)


def enrich_komga(settings,database,graph,request,recipe,result,book):
    current=book.get('metadata',{}).get('summary') or ''
    owned=current==result.get('tome_description') and result.get('description_komga_written')
    if book.get('metadata',{}).get('summaryLock') and not owned:
        result['description_komga_preserved']=True
        return
    provider=result.get('description_provider_summary','') if owned else current
    series_summaries=[result.get('metadata_summary') or '']
    titles=local_titles(settings,graph,recipe,series_summaries)
    result['description_series_summaries']=series_summaries
    if normalized(provider) in {normalized(s) for s in series_summaries}:
        provider=''  # A repeated series synopsis is not a volume synopsis.
    wiki,reference=wiki_volume(settings,database,recipe)
    import volume_synopsis
    selected=volume_synopsis.lookup(settings,Cache(database),recipe,result,book,provider,wiki,reference)
    result['description_language']=i18n.language(settings)
    result['description_selected']=selected
    if selected:
        if selected['source']=='Wikipédia':
            provider=''
            wiki={**wiki,'summary':selected['summary']}
            reference={**reference,'url':selected['url']}
        else:provider=selected['summary']
    if not selected:
        provider=''
        wiki={**wiki,'summary':''}
    text=compose(recipe,result,provider,wiki,reference,titles)
    result.setdefault('description_before',{})['komga']=result.get('description_before',{}).get('komga',{'summary':current,'summaryLock':book.get('metadata',{}).get('summaryLock',False)})
    result['description_provider_summary']=provider
    result['tome_description']=text
    if book.get('metadata',{}).get('summaryLock') and not owned:
        result['description_komga_preserved']=True
        return
    if current!=text:
        latest=request(settings['komga'],'api/v1/books/'+result['komga_book']).get('metadata',{})
        if (latest.get('summary') or '')!=current or latest.get('summaryLock',False)!=book.get('metadata',{}).get('summaryLock',False):
            result['description_komga_preserved']=True
            return
        with Cache(database).db() as db:
            import json
            before={'book':result['komga_book'],'summary':current,'summaryLock':book.get('metadata',{}).get('summaryLock',False)}
            db.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',('tome-description-before:'+result['komga_book'],json.dumps(before)))
        request(settings['komga'],'api/v1/books/'+result['komga_book']+'/metadata',{'summary':text,'summaryLock':True},method='PATCH')
    result['description_komga_written']=True
    result['book_metadata']={**book.get('metadata',{}),'summary':text,'summaryLock':True}


def jellyfin_overview(item,recipe,result,legacy_contents):
    current=item.get('Overview') or ''
    if item.get('LockData') or item.get('IsLocked'):
        return current
    if 'Overview' in (item.get('LockedFields') or []) and current!=result.get('description_jellyfin_written'):
        return current
    legacy=((result.get('metadata_summary') or '').strip()+'\n\nSommaire\n'+legacy_contents).strip()
    previous={normalized(legacy),normalized('Sommaire\n'+legacy_contents)}
    for summary in [result.get('metadata_summary') or '',*result.get('description_series_summaries',[])]:
        previous.update([normalized(summary),normalized(summary.strip()+'\n\nSommaire\n'+legacy_contents)])
    managed=not current or current==result.get('description_jellyfin_written') or normalized(current) in previous
    if not managed:
        return current
    result.setdefault('description_before',{}).setdefault('jellyfin',{'Overview':current,'LockedFields':item.get('LockedFields') or []})
    text=presentation(result.get('tome_description') or compose(recipe,result))
    result['description_jellyfin_written']=text
    return text
