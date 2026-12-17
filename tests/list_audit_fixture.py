"""Build synthetic local list evidence for read-only audit tests; no network."""
from pcm.parser import BASE, list_occurrences, list_metadata
from pcm.database import enqueue_page, record_source, record_refs, now, event
from pcm.verify import list_fingerprint, MAX_PAGE_SIZE
TABS = {'notice':0,'result':1,'past':2}

def list_url(tab):
    return f'{BASE}/pcm/list?CLASSNAME=PCMMSTLIST&Mode={TABS[tab]}'

def record_list(db, url, tab, number, html, text, *, count=None, complete=False, refresh=False):
    kind = 'notice' if tab == 'notice' else 'result'
    occurrences = list_occurrences(text)
    metadata = list_metadata(html,tab)
    if [r['fields']['案件番号'] for r in metadata]!=occurrences:
        raise ValueError('List DOM and visible ID sequence mismatch')
    with db:
        source_id = record_source(db, 'list', url, html.encode('utf-8'), number, text, scope=tab)
        record_refs(db, source_id, [(case_id,kind,None) for case_id in occurrences],metadata)
        for case_id in dict.fromkeys(occurrences):
            enqueue_page(db,case_id,kind,past=tab=='past',refresh=refresh)
        event(db,'list',f'{tab}:{number}','stored',f'{len(occurrences)} rows; source_id={source_id}')
        if count is not None:
            db.execute('INSERT INTO crawl_progress VALUES(?,?,?,?,?) ON CONFLICT(tab) DO UPDATE SET total_rows=excluded.total_rows,page_number=excluded.page_number,complete=excluded.complete,refresh=excluded.refresh',
                       (tab,count,number,int(complete),int(refresh)))
            db.execute("INSERT INTO crawl_pages VALUES(?,?,?,?) ON CONFLICT(tab,page_number) DO UPDATE SET source_id=excluded.source_id,fingerprint=excluded.fingerprint",(tab,number,source_id,list_fingerprint(metadata)))

def compare_page(db, tab, number, html, text):
    metadata = list_metadata(html, tab)
    if [r['fields']['案件番号'] for r in metadata] != list_occurrences(text):
        raise ValueError('List DOM and visible ID sequence mismatch')
    row = db.execute('SELECT fingerprint FROM crawl_pages WHERE tab=? AND page_number=?',(tab,number)).fetchone()
    return bool(row and row[0] == list_fingerprint(metadata)), metadata

def verify_page(db,tab,number,text,url,html):
    matches, metadata = compare_page(db,tab,number,html,text)
    with db:
        source_id=record_source(db,'list',url,html.encode(),number,text,scope=tab)
        kind='notice' if tab=='notice' else 'result'
        record_refs(db,source_id,[(i,kind,None) for i in list_occurrences(text)],metadata)
        event(db,'list',f'{tab}:{number}','verified' if matches else 'failed',f'source_id={source_id}')
    if not matches:
        raise ValueError(f'{tab}: verification mismatch on page {number}; use --restart')

def mark_verified(db,tab):
    with db: db.execute('INSERT INTO crawl_verification VALUES(?,?)',(tab,now()))
