"""Bounded, cached volume synopsis lookup on explicitly identified publisher series."""
import json
import re
import time
from html import unescape
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

# Explicit work identity, never a fuzzy title search or an assembly reference.
SERIES={'blue lock':('Blue Lock','https://www.pika.fr/livres-series-blue-lock/')}


def fetch(url):
    if urlsplit(url).hostname!='www.pika.fr':raise ValueError('Unexpected publisher')
    with urlopen(Request(url,headers={'User-Agent':'YomiNexus/0.2 (personal library metadata)'}),timeout=10) as response:
        if urlsplit(response.url).hostname!='www.pika.fr':raise ValueError('Unexpected redirect')
        body=response.read(2*1024*1024+1)
        if len(body)>2*1024*1024:raise ValueError('Publisher response too large')
        return body.decode('utf-8')


def links(html,base):
    return {urljoin(base,unescape(href)) for href in re.findall(r'href=["\x27]([^"\x27]+)',html)}


def parse(html,title,volume):
    for raw in re.findall(r'<script[^>]+type=["\x27]application/ld\+json["\x27][^>]*>(.*?)</script>',html,re.S):
        try:data=json.loads(raw)
        except ValueError:continue
        for book in data.get('@graph',[data]) if isinstance(data,dict) else []:
            if book.get('@type')!='Book' or book.get('inLanguage')!='fr':continue
            if book.get('name')!=title+' T'+str(int(volume)).zfill(2):continue
            summary=unescape(re.sub(r'<[^>]+>',' ',book.get('description',''))).strip()
            if summary and len(summary)<10000:
                return {'summary':summary,'url':book.get('url',''),'publisher':'Pika Édition','volume':str(volume),'isbn':book.get('isbn','')}
    return {}


def lookup(cache,recipe):
    title=recipe.get('reading_series') or recipe['title'];volume=str(recipe['volume'])
    source=SERIES.get(title.casefold())
    if not source or not re.fullmatch(r'\d{1,3}',volume):return {}
    key='publisher-summary:pika:'+title.casefold()+':'+volume
    with cache.db() as db:row=db.execute('SELECT payload FROM settings WHERE id=?',(key,)).fetchone()
    saved=json.loads(row[0]) if row else {}
    if saved.get('version')==2 and saved.get('checked',0)>time.time()-(604800 if saved.get('summary') else 21600):return saved
    try:
        index_key='publisher-index:pika:'+title.casefold()
        with cache.db() as db:row=db.execute('SELECT payload FROM settings WHERE id=?',(index_key,)).fetchone()
        index=json.loads(row[0]) if row else {}
        if index.get('version')!=2 or index.get('checked',0)<time.time()-604800:
            pending=[source[1]];visited=set();products=set()
            while pending and len(visited)<4:
                page=pending.pop(0)
                if page in visited:continue
                visited.add(page);found=links(fetch(page),page)
                products.update(u for u in found if re.fullmatch(r'https://www\.pika\.fr/livre/blue-lock-t\d+-\d{13}/',u))
                pending.extend(sorted(u for u in found if u.startswith(source[1]) and re.fullmatch(r'(?:(?:page/)?\d+/)?',u[len(source[1]):]) and u not in visited))
            index={'checked':time.time(),'products':sorted(products),'version':2}
            with cache.db() as db:db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(index_key,json.dumps(index)))
        choices=[u for u in index.get('products',[]) if re.search(r'/blue-lock-t0*'+str(int(volume))+r'-',u)]
        result=parse(fetch(choices[0]),source[0],volume) if len(choices)==1 else {}
    except (OSError,ValueError,TypeError,KeyError):return saved
    result.update(checked=time.time(),version=2)
    with cache.db() as db:db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(result)))
    return result
