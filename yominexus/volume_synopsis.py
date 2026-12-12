"""Volume-specific synopsis candidates, verified identities and language fallback.

No translation, no series synopsis substitution, no chapter/assembly mutations.
"""
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import i18n
from html import unescape
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

LANGUAGES=('fr','en','ja-Latn','ja')
HOSTS={'openlibrary.org','www.googleapis.com','api.mangadex.org'}
LOCK=threading.Lock()
LAST={}


def plain(text):
    if isinstance(text,dict):text=text.get('value','')
    return ' '.join(unescape(re.sub(r'<[^>]+>',' ',str(text or ''))).split())


def canonical(text):
    text=unicodedata.normalize('NFKD',text).casefold()
    return ''.join(c for c in text if c.isalnum() and not unicodedata.combining(c))


def language(text,declared=''):
    if declared.casefold().split('-')[0] in ('zh','ko'):return declared.casefold().split('-')[0]
    japanese=len(re.findall(r'[\u3040-\u30ff\u3400-\u9fff]',text))
    letters=sum(c.isalpha() for c in text)
    if japanese and japanese/max(1,letters)>=.3:return 'ja'
    declared={'fre':'fr','fra':'fr','eng':'en','jpn':'ja','ja-ro':'ja-Latn','ja-latn':'ja-Latn'}.get(declared.casefold(),declared.casefold().split('-')[0])
    # Work descriptions have no language field: classify only clear FR/EN text.
    words=set(re.findall(r"\w+",text.casefold()))
    fr=len(words & {'le','la','les','des','une','dans','avec','pour','mais','son','ses','est','qui','sur','aux','leur','cette'})
    en=len(words & {'the','a','an','with','his','her','their','is','are','and','but','when','from','this','they','who'})
    if fr>=3 and fr>en:return 'fr'
    if en>=3 and en>fr:return 'en'
    if declared in LANGUAGES:return declared
    return 'und'


def volume_title(text):
    text=unicodedata.normalize('NFKC',plain(text)).strip()
    # Reject collections and ranges instead of treating their first digit as a tome.
    if re.search(r'\b(?:omnibus|integrale?|collector|collection|box\s*set|light\s*novel)\b|\d+\s*[-–/]\s*\d+',text,re.I):return '',None
    patterns=[r'^(.*?)\s*[,.:\-–]?\s*(?:tome|vol(?:ume)?\.?|t\.?|#)\s*(\d{1,4})\s*$',
              r'^(.*?)\s*第?\s*(\d{1,4})\s*巻\s*$',r'^(.*?)\s*[,.:\-–(\[]?\s*(\d{1,4})\s*[)\]]?\s*$']
    for pattern in patterns:
        match=re.fullmatch(pattern,text,re.I)
        if match and match[1].strip():return match[1].strip(' ,.:–-'),int(match[2])
    return '',None


def matches(title,identity,authors=(),isbns=()):
    base,volume=volume_title(title)
    if volume!=identity['volume']:return False
    if canonical(base) not in {canonical(x) for x in identity['titles']}:return False
    # Title/number remain required even with an ISBN: reject series-wide works.
    known=identity.get('authors',[])
    if known and authors:
        def tokens(name):return set(re.findall(r'\w+',unicodedata.normalize('NFKD',name).casefold()))
        if not any(tokens(a)==tokens(b) for a in authors for b in known):return False
    return True


def archive_isbn(text):
    digits = re.sub(r'[\s-]', '', text or '')
    if not re.fullmatch(r'97[89]\d{10}', digits):
        return ''
    return digits if sum(int(digit) * (1 if i % 2 == 0 else 3)
                         for i, digit in enumerate(digits)) % 10 == 0 else ''


def identify_archive_volume(manager, item, archive, metadata):
    """Confirm a whole-book archive with evidence independent of Suwayomi numbering."""
    from volume_automation import catalog_identity
    import wikipedia_contents

    isbn = archive_isbn(metadata.findtext('GTIN'))
    format_name = canonical(metadata.findtext('Format') or '')
    book_format = format_name in {'tome', 'volume', 'tankobon'}
    bookmarks = []
    for page in metadata.findall('./Pages/Page'):
        marker = re.fullmatch(r'(?:chapter|chapitre)\s+(\d{1,5})(?:\s*[:–—-].+)?',
                              page.get('Bookmark', '').strip(), re.I)
        if marker and re.fullmatch(r'\d{1,6}', page.get('Image', '')):
            bookmarks.append((int(page.get('Image')), str(int(marker[1]))))
    pages = sum(entry.filename.lower().endswith(('.jpg', '.jpeg', '.png', '.webp', '.avif', '.gif', '.bmp'))
                and not entry.is_dir() for entry in archive.infolist())
    chapter_numbers = [chapter for _, chapter in bookmarks]
    has_contents = (len(set(chapter_numbers)) == len(bookmarks) >= 2
                    and [position for position, _ in bookmarks] == sorted({position for position, _ in bookmarks})
                    and bookmarks[-1][0] < pages - 1)
    check_isbn = isbn and (book_format or not format_name) and pages >= 80
    if not (has_contents or check_isbn):
        return None

    catalogue = catalog_identity(manager, item)
    titles = [item['title'], catalogue.get('title') or item['title']]
    titles.extend(alt.get('title', '') if isinstance(alt, dict) else alt
                  for alt in catalogue.get('alternate_titles', []))
    titles = [title for title in titles if isinstance(title, str) and title]
    title = metadata.findtext('Title') or ''
    base, declared = ('', None) if re.fullmatch(r'(?:chapter|chapitre)\s+\d+(?:\.\d+)?', title.strip(), re.I) else volume_title(title)
    if base and canonical(base) not in {canonical(name) for name in titles}:
        return None

    if check_isbn:
        try:
            edition = fetch(manager, 'https://openlibrary.org/isbn/' + isbn + '.json')
            published, volume = volume_title(edition.get('title', ''))
            # Without an explicit format, require independent pagination as well.
            if ((book_format or edition.get('number_of_pages') == pages)
                    and isbn in edition.get('isbn_13', []) and edition.get('publishers')
                    and canonical(published) in {canonical(name) for name in titles}
                    and volume and (declared is None or volume == declared)):
                return volume
        except (OSError, ValueError, TypeError, KeyError):
            pass

    if has_contents and manager.settings.get('assembly', {}).get('wikipedia'):
        identity = dict(catalogue, alternate_titles=titles)
        rows, _, detail = wikipedia_contents.contents(manager, item, identity)
        if detail.startswith('Wikipédia indisponible'):
            return None
        exact = [int(row['volume']) for row in rows
                 if row.get('chapters') == chapter_numbers and not row.get('conflicts') and not row.get('gaps')]
        if len(exact) == 1 and (declared is None or declared == exact[0]):
            return exact[0]
    return None


class Redirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if urlsplit(newurl).scheme!='https' or urlsplit(newurl).hostname!=urlsplit(req.full_url).hostname:
            raise ValueError('Unexpected metadata redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def cached(cache,key):
    with cache.db() as db:row=db.execute('SELECT payload FROM settings WHERE id=?',(key,)).fetchone()
    return json.loads(row[0]) if row else {}


def store(cache,key,value):
    with cache.db() as db:db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(value)))


def fetch(cache,url,ttl=604800):
    host=urlsplit(url).hostname
    if host not in HOSTS or urlsplit(url).scheme!='https':raise ValueError('Unexpected metadata origin')
    key='synopsis-http:'+hashlib.sha256(url.encode()).hexdigest()
    saved=cached(cache,key)
    if saved.get('checked',0)>time.time()-ttl:return saved['data']
    status_key='synopsis-status:'+host
    status=cached(cache,status_key)
    if status.get('retry_after',0)>time.time():
        if 'data' in saved:return saved['data']
        raise OSError('Metadata service cooling down')
    try:
        with LOCK:
            interval=1.1 if host=='openlibrary.org' else .25
            delay=LAST.get(host,0)+interval-time.monotonic()
            if delay>0:time.sleep(delay)
            LAST[host]=time.monotonic()
            req=Request(url,headers={'User-Agent':'YomiNexus/0.2 (volume metadata lookup)','Accept':'application/json'})
            with build_opener(Redirect()).open(req,timeout=10) as response:
                body=response.read(3*1024*1024+1)
                if len(body)>3*1024*1024:raise ValueError('Metadata response too large')
                data=json.loads(body)
        store(cache,key,{'checked':time.time(),'data':data})
        store(cache,status_key,{'checked':time.time(),'state':'reachable'})
        return data
    except (OSError,ValueError) as error:
        code=error.code if isinstance(error,HTTPError) else None
        store(cache,status_key,{'checked':time.time(),'state':'unavailable','http_status':code,'retry_after':time.time()+(3600 if code in (403,429) else 60)})
        if 'data' in saved:return saved['data']
        raise OSError('Metadata service unavailable') from None


def candidate(summary,source,declared='',url='',**extra):
    text=plain(summary)
    if not 30<=len(text)<=15000:return {}
    return dict(summary=text,source=source,language=language(text,declared),url=url,**extra)


def google(cache,identity,key,languages=LANGUAGES):
    if not key:return []
    output=[]
    queries=['isbn:'+n for n in identity['isbns'][:1]]
    titles=list(dict.fromkeys(unicodedata.normalize('NFKC',title).replace('’',"'").replace('‘',"'").replace('"','') for title in identity['titles']))
    queries.extend('intitle:"'+title+'" '+str(identity['volume']) for title in titles[:3])
    for query in queries:
        data=fetch(cache,'https://www.googleapis.com/books/v1/volumes?'+urlencode({'q':query,'maxResults':40,'printType':'books','key':key}),ttl=86400)
        for item in data.get('items',[]):
            info=item.get('volumeInfo',{})
            title=info.get('title','')
            if not matches(title,identity,info.get('authors',[])):
                title+=' '+info.get('subtitle','')
            if not matches(title,identity,info.get('authors',[])):continue
            identifier=item.get('id','')
            if not re.fullmatch(r'[\w-]{1,100}',identifier):continue
            row=candidate(info.get('description'),'Google Books',info.get('language',''),'https://books.google.com/books?id='+identifier,
                          matched_title=title,volume=identity['volume'],isbn=next((x.get('identifier','') for x in info.get('industryIdentifiers',[]) if x.get('type')=='ISBN_13'),'') )
            if row:output.append(row)
        if any(r['language']==languages[0] for r in output):break
    return output


def openlibrary(cache,identity,languages=LANGUAGES):
    output=[]
    q='title:"'+identity['titles'][0].replace('"','')+'"'
    data=fetch(cache,'https://openlibrary.org/search.json?'+urlencode({'q':q,'limit':100,'fields':'key,title,author_name,isbn','lang':languages[0]}))
    docs=[d for d in data.get('docs',[]) if matches(d.get('title',''),identity,d.get('author_name',[]))]
    if not docs:
        # A long series may be truncated in the shared index. One targeted lookup.
        data=fetch(cache,'https://openlibrary.org/search.json?'+urlencode({'q':q+' '+str(identity['volume']),'limit':10,'fields':'key,title,author_name,isbn','lang':languages[0]}))
        docs=[d for d in data.get('docs',[]) if matches(d.get('title',''),identity,d.get('author_name',[]))]
    for doc in docs[:2]:
        key=doc.get('key','')
        if not re.fullmatch(r'/works/OL\d+W',key):continue
        work=fetch(cache,'https://openlibrary.org'+key+'.json')
        if not matches(work.get('title',''),identity,doc.get('author_name',[])):continue
        row=candidate(work.get('description'),'Open Library',url='https://openlibrary.org'+key,matched_title=work['title'],volume=identity['volume'])
        if row:output.append(row)
        if row.get('language')==languages[0]:continue
        editions=fetch(cache,'https://openlibrary.org'+key+'/editions.json?limit=20')
        for edition in editions.get('entries',[]):
            if not matches(edition.get('title',''),identity):continue
            # Edition language alone cannot prove the language of a work synopsis.
            langs=edition.get('languages',[])
            declared=langs[0].get('key','').rsplit('/',1)[-1] if len(langs)==1 else ''
            edkey=edition.get('key','')
            if not re.fullmatch(r'/books/OL\d+M',edkey):continue
            row=candidate(edition.get('description'),'Open Library',declared,'https://openlibrary.org'+edkey,
                          matched_title=edition['title'],volume=identity['volume'],isbn=next(iter(edition.get('isbn_13',[])) ,''))
            if row:output.append(row)
    return output


def choose(rows,series_summaries=(),languages=LANGUAGES):
    excluded={canonical(plain(x)) for x in series_summaries if plain(x)}
    accepted=[r for r in rows if r.get('summary') and r.get('language') in languages and canonical(r['summary']) not in excluded]
    if not accepted:return {}
    # Stable source order within a language; language always wins over source.
    return min(accepted,key=lambda row:languages.index(row['language']))


def aliases(cache,recipe,titles):
    identifier=str(recipe.get('provider_id') or '')
    if not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',identifier):return titles
    try:
        manga=fetch(cache,'https://api.mangadex.org/manga/'+identifier).get('data',{})
        if manga.get('id')!=identifier:return titles
        attrs=manga.get('attributes',{})
        localized=[attrs.get('title',{}),*attrs.get('altTitles',[])]
        variants=[value for lang in ('en','fr','ja-ro','ja') for row in localized for key,value in row.items() if key==lang]
        variants.extend(value for row in localized for value in row.values())
        if not {canonical(x) for x in titles}&{canonical(x) for x in variants}:return titles
        return list(dict.fromkeys([*titles,*[x for x in variants if isinstance(x,str) and 0<len(x)<=300]]))
    except (OSError,ValueError,TypeError,KeyError):return titles


def lookup(settings,cache,recipe,result,book,provider,wiki,reference):
    cfg=settings.get('tome_summaries',{})
    languages=i18n.content_languages(settings)
    rows=[]
    previous=result.get('description_selected',{})
    if not provider and previous.get('summary'):rows.append(previous)
    if provider:
        source=previous.get('source') or ('Pika Édition' if result.get('description_publisher',{}).get('summary')==provider else 'Komga / Komf')
        declared=previous.get('language') or ('fr' if source=='Pika Édition' else '')
        row=candidate(provider,source,declared,previous.get('url',''))
        if row:rows.append(row)
    if wiki.get('summary'):
        row=candidate(wiki['summary'],'Wikipédia',wiki.get('summary_language','en'),reference.get('url',''))
        if row:rows.append(row)
    excluded=result.get('description_series_summaries',[])
    selected=choose(rows,excluded,languages)
    if not cfg.get('enabled',True):return selected
    if selected.get('language')==languages[0]:return selected
    if 'fr' in languages and cfg.get('publishers',True):
        import publisher_summary
        publisher=publisher_summary.lookup(cache,recipe)
        if publisher.get('summary'):
            result['description_publisher']=publisher
            rows.append(candidate(publisher['summary'],publisher.get('publisher','Éditeur'),'fr',publisher.get('url','')))
    selected=choose(rows,excluded,languages)
    if selected.get('language')==languages[0]:return selected
    try:volume=int(str(recipe['volume']))
    except ValueError:return selected
    authors=[a['name'] for a in book.get('metadata',{}).get('authors',[]) if a.get('role') in ('writer','penciller') and a.get('name')]
    identity={'volume':volume,'titles':list(dict.fromkeys(t for t in [recipe.get('reading_series'),recipe.get('title'),result.get('metadata_title')] if t)),
              'authors':authors,'isbns':[n for n in [re.sub(r'[^\dX]','',book.get('metadata',{}).get('isbn',''))] if len(n) in (10,13)]}
    identity['titles']=aliases(cache,recipe,identity['titles'])
    diagnostics={}
    # API failures are isolated: preserve an existing synopsis and try the other service.
    key=cfg.get('google_books_key') or os.environ.get('MANGA_GOOGLE_BOOKS_KEY','')
    if cfg.get('google_books',True) and key:
        try:rows.extend(google(cache,identity,key,languages));diagnostics['google_books']='checked'
        except (OSError,ValueError,TypeError,KeyError):diagnostics['google_books']='unavailable'
    else:diagnostics['google_books']='key_required' if cfg.get('google_books',True) else 'disabled'
    if cfg.get('open_library',True) and choose(rows,excluded,languages).get('language')!=languages[0]:
        try:rows.extend(openlibrary(cache,identity,languages));diagnostics['open_library']='checked'
        except (OSError,ValueError,TypeError,KeyError):diagnostics['open_library']='unavailable'
    result['description_lookup_status']=diagnostics
    return choose(rows,excluded,languages)
