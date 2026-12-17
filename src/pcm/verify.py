"""Read-only verification of the current database; never repairs data."""
import json
import re
from collections import Counter, defaultdict
from xml.etree.ElementTree import ParseError
from .database import digest, page_url, document_declarations
from .parser import (parse_detail, detail_metadata, list_metadata, list_occurrences,
                     feed_items, rss_metadata, detect_document, download_url, FEEDS)
TABS = ('notice', 'result', 'past')
MAX_PAGE_SIZE = 100


def list_fingerprint(metadata):
    rows = [{key: value for key, value in row.items() if key != 'new'} for row in metadata]
    return digest(json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode())


def verification_evidence(db, tab, verified_at, checkpoints, list_sources):
    """Match a completed traversal to the original page captures and events."""
    def relevant_run(run, verifying):
        try:
            args = json.loads(run['arguments'])
            return (args.get('command') == 'crawl' and args.get('tab') in (tab, 'all')
                    and args.get('verify') is verifying)
        except (ValueError, TypeError, AttributeError):
            return False

    runs = db.execute("SELECT * FROM runs WHERE command='crawl' ORDER BY run_id DESC")
    run = next((r for r in runs if relevant_run(r, True)), None)
    if (run is None or not run['ended_at'] or run['state'] not in ('success','failed','interrupted')
            or not run['started_at'] <= verified_at <= run['ended_at']):
        return False
    events = list(db.execute("SELECT * FROM run_events WHERE run_id=? AND stage='list' AND target LIKE ? ORDER BY event_id", (run['run_id'],tab+':%')))
    if len(events) != len(checkpoints):
        return False
    # Retrieve the baseline events once per tab, rather than scanning the growing
    # event history once for every list page.
    stored_events = {}
    for stored in db.execute("""SELECT e.target,e.message,e.observed_at,r.*
        FROM run_events e JOIN runs r USING(run_id)
        WHERE e.stage='list' AND e.target LIKE ? AND e.outcome='stored'
        AND e.run_id<? ORDER BY e.event_id""", (tab+':%',run['run_id'])):
        stored_events[stored['target']] = stored

    for event, (number, source_id, fingerprint, count) in zip(events, checkpoints):
        match = re.fullmatch(r'source_id=([0-9]+)', event['message'])
        if (event['target'] != f'{tab}:{number}' or event['outcome'] != 'verified' or not match
                or not run['started_at'] <= event['observed_at'] <= verified_at):
            return False
        if list_sources.get(int(match[1])) != (tab, number, fingerprint, count):
            return False
        stored = stored_events.get(event['target'])
        if (stored is None or stored['message'] != f'{count} rows; source_id={source_id}'
                or not relevant_run(stored, False)
                or not stored['started_at'] <= stored['observed_at'] <= event['observed_at']):
            return False
    return True


def verify(db, complete=False, *, complete_archive=False):
    counts = Counter()
    errors = []
    list_sources = {}
    latest_rss = {}
    latest_responses = {}
    def check(condition, message):
        if not condition:
            errors.append(message)
    def compare_refs(sid, expected):
        rows = db.execute('SELECT position,case_id,kind,item_xml,metadata FROM source_refs WHERE source_id=? ORDER BY position',(sid,))
        actual = [(r[0],r[1],r[2],r[3],json.loads(r[4]) if r[4] is not None else None) for r in rows]
        expected = [(i,*row) for i,row in enumerate(expected)]
        check(actual == expected, f'Source {sid}: references or metadata mismatch')
    check([r[0] for r in db.execute('PRAGMA integrity_check')] == ['ok'], 'SQLite integrity_check failed')
    check(not db.execute('PRAGMA foreign_key_check').fetchone(), 'Foreign key violation')
    for sha, body in db.execute('SELECT sha256,body FROM blobs'):
        check(digest(body)==sha, f'Blob hash mismatch: {sha}')
        counts['blobs']+=1
    for rid, cid, kind, fp, raw in db.execute('SELECT revision_id,case_id,kind,fingerprint,snapshot FROM revisions'):
        counts['revisions']+=1
        check(digest(raw.encode())==fp,f'Revision {rid}: hash mismatch')
        try:
            data=json.loads(raw)
            check((cid,kind)==(data['id'],data['kind']),f'Revision {rid}: identity mismatch')
            docs=[dict(r) for r in db.execute('SELECT section,label,url,declared_format FROM documents WHERE revision_id=? ORDER BY position',(rid,))]
            check(docs==data['documents'],f'Revision {rid}: document references mismatch')
            check(db.execute('SELECT 1 FROM page_observations WHERE revision_id=?',(rid,)).fetchone() is not None,f'Revision {rid}: no source observation')
        except (ValueError,KeyError,TypeError) as exc:
            errors.append(f'Revision {rid}: {exc}')
    for sid, category, scope, url, body, text, source_number, last_seen in db.execute('SELECT source_id,category,scope,url,body,visible_text,page_number,last_seen FROM sources JOIN blobs USING(sha256)'):
        counts['sources']+=1
        try:
            if category=='list':
                meta=list_metadata(body,scope)
                ids=list_occurrences(text)
                check(ids==[m['fields']['案件番号'] for m in meta], f'Source {sid}: visible IDs mismatch')
                compare_refs(sid,[(m['fields']['案件番号'],'notice' if scope=='notice' else 'result',None,m) for m in meta])
                list_sources[sid] = (scope, source_number, list_fingerprint(meta), len(meta))
                counts['list_rows']+=len(meta)
            elif category in ('rss','rss_rejection'):
                if FEEDS.get(scope)!=url:
                    errors.append(f'Source {sid}: RSS source URL mismatch')
                    continue
                order = (last_seen, sid)
                if scope not in latest_responses or order > latest_responses[scope][0]:
                    latest_responses[scope] = (order, category)
                if category=='rss_rejection':
                    counts['rss_rejections']+=1
                    check(not db.execute('SELECT 1 FROM source_refs WHERE source_id=?',(sid,)).fetchone(),
                          f'Source {sid}: rejected RSS has references')
                    try:
                        feed_items(body,scope)
                    except (ValueError,ParseError):
                        pass  # Invalid raw response retained as evidence, never a case observation.
                    else:
                        errors.append(f'Source {sid}: valid RSS marked as rejected')
                    continue
                items=feed_items(body,scope)
                grouped = defaultdict(list)
                for cid, k, xml in items:
                    grouped[cid,k].append(xml)
                for key, values in grouped.items():
                    order = (last_seen, sid)
                    if key not in latest_rss or order > latest_rss[key][0]:
                        latest_rss[key] = (order, digest(json.dumps(sorted(values),ensure_ascii=False).encode()))
                compare_refs(sid,[(cid,k,x,rss_metadata(x)) for cid,k,x in items])
                counts['rss_items']+=len(items)
            elif category=='detail':
                requests=list(db.execute('SELECT case_id,kind FROM detail_requests WHERE source_id=?',(sid,)))
                check(len(requests)==1,f'Source {sid}: detail request identity missing or ambiguous')
                if len(requests)!=1: continue
                cid,kind=requests[0]
                revisions=list(db.execute('SELECT snapshot FROM page_observations JOIN revisions USING(revision_id) WHERE source_id=?',(sid,)))
                if not revisions:
                    counts['unparsed_detail_sources']+=1
                    continue  # failed captures retained as evidence
                data=parse_detail(body,url,cid,kind)
                check(all(json.loads(r[0])==data for r in revisions), f'Source {sid}: parsed snapshot mismatch')
                compare_refs(sid,[(cid,kind,None,detail_metadata(body))])
                counts['detail_observations']+=1
            else: errors.append(f'Source {sid}: unknown category {category}')
        except (ValueError,KeyError,TypeError,AttributeError,ParseError) as exc:
            errors.append(f'Source {sid}: {exc}')
    for scope, (_, category) in latest_responses.items():
        check(category=='rss', f'Latest {scope} RSS response was rejected')
    actual_rss = {(cid,kind): fp for cid,kind,fp in db.execute('SELECT case_id,kind,fingerprint FROM rss_items')}
    check(actual_rss == {key: value[1] for key,value in latest_rss.items()}, 'RSS latest fingerprint index mismatch')
    for rid,url,body,media,fmt,size,filename,stamp in db.execute('SELECT revision_id,url,body,media_type,detected_format,size,filename,observed_at FROM document_revisions JOIN blobs USING(sha256)'):
        counts['document_revisions']+=1
        try:
            declared = document_declarations(db, url, stamp)
            check(download_url(url) and len(body)==size and detect_document(body,media,url,declared,filename)==fmt,f'Document revision {rid}: format/size mismatch')
        except ValueError as exc: errors.append(f'Document revision {rid}: {exc}')
    queries={
        'Invalid current page revision': 'SELECT count(*) FROM pages p JOIN revisions r USING(revision_id) WHERE p.case_id!=r.case_id OR p.kind!=r.kind OR p.revision_id!=(SELECT max(revision_id) FROM revisions WHERE case_id=p.case_id AND kind=p.kind)',
        'Missing current page': 'SELECT count(*) FROM revisions r WHERE NOT EXISTS(SELECT 1 FROM pages p WHERE p.case_id=r.case_id AND p.kind=r.kind)',
        'Invalid current document revision': 'SELECT count(*) FROM document_assets a JOIN document_revisions r USING(revision_id) WHERE a.url!=r.url OR a.revision_id!=(SELECT max(revision_id) FROM document_revisions WHERE url=a.url)',
        'Missing current document': 'SELECT count(*) FROM document_revisions r WHERE NOT EXISTS(SELECT 1 FROM document_assets a WHERE a.url=r.url)',
        'Unqueued discovered page': "SELECT count(*) FROM (SELECT DISTINCT case_id,kind FROM source_refs JOIN sources USING(source_id) WHERE category IN ('rss','list') AND (category='rss' OR source_id IN (SELECT source_id FROM crawl_pages))) q WHERE NOT EXISTS(SELECT 1 FROM pages p WHERE p.case_id=q.case_id AND p.kind=q.kind) AND NOT EXISTS(SELECT 1 FROM pending_pages p WHERE p.case_id=q.case_id AND p.kind=q.kind)",
        'Missing past route evidence': "SELECT count(*) FROM source_refs JOIN sources USING(source_id) WHERE category='list' AND scope='past' AND source_id IN (SELECT source_id FROM crawl_pages) AND NOT EXISTS(SELECT 1 FROM past_cases p WHERE p.case_id=source_refs.case_id)",
    }
    for label,sql in queries.items():
        n=db.execute(sql).fetchone()[0]; check(n==0,f'{label}: {n}')
    for cid,kind,raw in db.execute('SELECT p.case_id,p.kind,r.snapshot FROM pages p JOIN revisions r USING(revision_id)'):
        data=json.loads(raw)
        queued=db.execute('SELECT 1 FROM pending_pages WHERE case_id=? AND kind=?',(cid,kind)).fetchone()
        # A newly discovered past result may require its related notice after result retrieval.
        result_pending=db.execute("SELECT 1 FROM pending_pages WHERE case_id=? AND kind='result'",(cid,)).fetchone()
        check(data['url']==page_url(db,cid,kind) or queued or (kind=='notice' and result_pending),f'Unqueued route change: {cid} {kind}')
        if kind=='result' and data['related_notice']:
            check(db.execute("SELECT 1 FROM pages WHERE case_id=? AND kind='notice' UNION ALL SELECT 1 FROM pending_pages WHERE case_id=? AND kind='notice'",(cid,cid)).fetchone() is not None,f'Missing related notice: {cid}')
    # All discovered official links, including those no longer on the current page.
    for url, in db.execute("""SELECT DISTINCT d.url FROM documents d
        WHERE NOT EXISTS (SELECT 1 FROM document_assets a WHERE a.url=d.url)
          AND NOT EXISTS (SELECT 1 FROM pending_documents p WHERE p.url=d.url)"""):
        check(False, f'Unqueued document: {url}')
    completed=set(); verified=set()
    for tab,total,number,done,refresh in db.execute('SELECT * FROM crawl_progress'):
        numbers=[r[0] for r in db.execute('SELECT page_number FROM crawl_pages WHERE tab=? ORDER BY page_number',(tab,))]
        check(numbers==list(range(1,number+1)),f'{tab}: checkpoint sequence mismatch')
        checkpoints = []
        rows = db.execute('SELECT page_number,source_id,fingerprint FROM crawl_pages WHERE tab=? ORDER BY page_number',(tab,))
        for n, sid, fp in rows:
            expected = max(0,min(MAX_PAGE_SIZE,total-(n-1)*MAX_PAGE_SIZE))
            check(list_sources.get(sid)==(tab,n,fp,expected),f'{tab}:{n}: checkpoint mismatch')
            checkpoints.append((n,sid,fp,expected))
        if done:
            check(number==max(1,(total+MAX_PAGE_SIZE-1)//MAX_PAGE_SIZE),f'{tab}: incomplete completed scan')
            completed.add(tab)
        marker = db.execute('SELECT verified_at FROM crawl_verification WHERE tab=?',(tab,)).fetchone()
        if marker:
            valid = bool(done and checkpoints and verification_evidence(db, tab, marker[0], checkpoints, list_sources))
            check(valid, f'{tab}: missing or inconsistent verification evidence')
            if valid:
                verified.add(tab)
    for url, in db.execute('SELECT url FROM pending_documents'):
        check(download_url(url),f'Invalid pending download URL: {url}')
    pending={t:dict(db.execute(f'SELECT count(*) AS total,count(error) AS failed FROM {t}').fetchone()) for t in ('pending_pages','pending_documents')}
    coverage={'pending':pending,'incomplete_tabs':sorted(set(TABS)-completed),'unverified_tabs':sorted(set(TABS)-verified)}
    integrity_ok = not errors
    metadata_complete = (integrity_ok and not coverage['incomplete_tabs']
                         and not coverage['unverified_tabs'] and not pending['pending_pages']['total'])
    archive_complete = metadata_complete and not pending['pending_documents']['total']
    passed = integrity_ok and (not complete or metadata_complete) and (not complete_archive or archive_complete)
    return {'integrity_ok': integrity_ok, 'complete': metadata_complete,
            'archive_complete': archive_complete, 'passed': passed, 'counts': dict(counts),
            'coverage': coverage, 'errors': errors}
