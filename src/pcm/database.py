"""Database for the e-Gov collector."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from .cases import SQL as CASES_VIEW
from .parser import feed_items, download_url, case_url, result_mode, rss_metadata


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Database(sqlite3.Connection):
    run_id = None


def connect(path, *, readonly=False):
    path = Path(path)
    if not readonly: path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro" if readonly else path, uri=readonly, timeout=30, factory=Database)
    db.row_factory = sqlite3.Row
    try:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        existing = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone()
        if version != 1 and (version != 0 or existing):
            raise ValueError('Unsupported DB schema')
        db.execute('PRAGMA foreign_keys=ON')
        if readonly:
            if version != 1: raise ValueError('Database not initialized')
            db.execute(CASES_VIEW)
            db.execute('PRAGMA query_only=ON')
            return db
        db.execute('PRAGMA journal_mode=WAL')
        if version == 0:
            db.executescript('''BEGIN IMMEDIATE;
            CREATE TABLE pending_pages (case_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('notice','result')), priority INTEGER NOT NULL CHECK(priority IN (0,1)), refresh INTEGER NOT NULL CHECK(refresh IN (0,1)), error TEXT, PRIMARY KEY(case_id,kind));
            CREATE TABLE past_cases (case_id TEXT PRIMARY KEY);
            CREATE TABLE blobs (sha256 TEXT PRIMARY KEY, body BLOB NOT NULL);
            CREATE TABLE revisions (revision_id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('notice','result')), observed_at TEXT NOT NULL, fingerprint TEXT NOT NULL, snapshot TEXT NOT NULL);
            CREATE INDEX revisions_case ON revisions(case_id,kind,revision_id);
            CREATE TABLE pages (case_id TEXT NOT NULL, kind TEXT NOT NULL, revision_id INTEGER NOT NULL REFERENCES revisions, checked_at TEXT NOT NULL, PRIMARY KEY(case_id,kind));
            CREATE INDEX pages_revision ON pages(revision_id);
            CREATE TABLE sources (source_id INTEGER PRIMARY KEY, category TEXT NOT NULL, scope TEXT NOT NULL, url TEXT NOT NULL, page_number INTEGER NOT NULL, sha256 TEXT NOT NULL REFERENCES blobs, visible_text TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, UNIQUE(category,scope,url,page_number,sha256,visible_text));
            CREATE TABLE source_refs (source_id INTEGER NOT NULL REFERENCES sources, position INTEGER NOT NULL, case_id TEXT NOT NULL, kind TEXT NOT NULL, item_xml TEXT, metadata TEXT, PRIMARY KEY(source_id,position));
            CREATE INDEX source_refs_case ON source_refs(case_id,kind);
            CREATE TABLE documents (revision_id INTEGER NOT NULL REFERENCES revisions, position INTEGER NOT NULL, section TEXT NOT NULL, label TEXT NOT NULL, url TEXT NOT NULL, declared_format TEXT, PRIMARY KEY(revision_id,position));
            CREATE INDEX documents_url ON documents(url);
            CREATE TABLE document_revisions (revision_id INTEGER PRIMARY KEY, url TEXT NOT NULL, observed_at TEXT NOT NULL, sha256 TEXT NOT NULL REFERENCES blobs, media_type TEXT NOT NULL, detected_format TEXT NOT NULL, filename TEXT, size INTEGER NOT NULL);
            CREATE TABLE document_rejections (rejection_id INTEGER PRIMARY KEY, url TEXT NOT NULL, observed_at TEXT NOT NULL, sha256 TEXT NOT NULL REFERENCES blobs, media_type TEXT NOT NULL, filename TEXT, reason TEXT NOT NULL);
            CREATE INDEX document_history ON document_revisions(url,revision_id);
            CREATE TABLE document_assets (url TEXT PRIMARY KEY, revision_id INTEGER NOT NULL REFERENCES document_revisions, checked_at TEXT NOT NULL);
            CREATE TABLE pending_documents (url TEXT PRIMARY KEY, priority INTEGER NOT NULL CHECK(priority IN (0,1)), error TEXT);
            CREATE TABLE crawl_progress (tab TEXT PRIMARY KEY, total_rows INTEGER NOT NULL, page_number INTEGER NOT NULL, complete INTEGER NOT NULL CHECK(complete IN (0,1)), refresh INTEGER NOT NULL CHECK(refresh IN (0,1)));
            CREATE TABLE detail_requests (source_id INTEGER NOT NULL REFERENCES sources, case_id TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY(source_id,case_id,kind));
            CREATE TABLE page_observations (source_id INTEGER NOT NULL REFERENCES sources, revision_id INTEGER NOT NULL REFERENCES revisions, PRIMARY KEY(source_id,revision_id));
            CREATE INDEX page_observations_revision ON page_observations(revision_id);
            CREATE TABLE rss_items (case_id TEXT NOT NULL, kind TEXT NOT NULL, fingerprint TEXT NOT NULL, PRIMARY KEY(case_id,kind));
            CREATE TABLE crawl_pages (tab TEXT NOT NULL REFERENCES crawl_progress, page_number INTEGER NOT NULL, source_id INTEGER NOT NULL REFERENCES sources, fingerprint TEXT NOT NULL, PRIMARY KEY(tab,page_number));
            CREATE TABLE crawl_verification (tab TEXT PRIMARY KEY REFERENCES crawl_progress, verified_at TEXT NOT NULL);
            CREATE TABLE runs (run_id INTEGER PRIMARY KEY, command TEXT NOT NULL, arguments TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, state TEXT NOT NULL, error TEXT);
            CREATE TABLE run_events (event_id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES runs, observed_at TEXT NOT NULL, stage TEXT NOT NULL, target TEXT NOT NULL, outcome TEXT NOT NULL, message TEXT NOT NULL);
            CREATE INDEX run_events_run ON run_events(run_id,event_id);
            PRAGMA user_version=1;
            COMMIT;''')
        db.execute(CASES_VIEW)
        return db
    except BaseException:
        db.close()
        raise


def event(db, stage, target, outcome, message=''):
    if db.run_id is not None:
        db.execute('INSERT INTO run_events(run_id,observed_at,stage,target,outcome,message) VALUES(?,?,?,?,?,?)',
                   (db.run_id,now(),stage,target,outcome,message))


def record_source(db, category, url, raw, page_number=0, visible_text='', *, scope=''):
    sha = digest(raw)
    stamp = datetime.now(timezone.utc).isoformat(timespec='microseconds') if category in ('rss','rss_rejection') else now()
    db.execute('INSERT OR IGNORE INTO blobs VALUES(?,?)', (sha, raw))
    return db.execute(
        'INSERT INTO sources(category,scope,url,page_number,sha256,visible_text,first_seen,last_seen) '
        'VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(category,scope,url,page_number,sha256,visible_text) '
        'DO UPDATE SET last_seen=excluded.last_seen RETURNING source_id',
        (category,scope,url,page_number,sha,visible_text,stamp,stamp)).fetchone()[0]


def record_refs(db, source_id, refs, metadata=None):
    refs = list(refs)
    if metadata is None:
        metadata = [rss_metadata(xml) if xml is not None else None for _,_,xml in refs]
    if len(metadata)!=len(refs): raise ValueError('Source reference metadata count mismatch')
    db.executemany('INSERT OR IGNORE INTO source_refs VALUES(?,?,?,?,?,?)',
                   [(source_id,i,case_id,kind,xml,json.dumps(meta,ensure_ascii=False) if meta is not None else None)
                    for i,((case_id,kind,xml),meta) in enumerate(zip(refs,metadata))])


def current_page(db, case_id, kind):
    row = db.execute('SELECT snapshot FROM pages JOIN revisions USING(revision_id) WHERE pages.case_id=? AND pages.kind=?', (case_id,kind)).fetchone()
    return json.loads(row[0]) if row else None


def page_url(db, case_id, kind):
    past = db.execute('SELECT 1 FROM past_cases WHERE case_id=?',(case_id,)).fetchone() is not None
    result = current_page(db,case_id,'result') if kind=='notice' else None
    return case_url(case_id,kind,archive=bool(result and result['related_notice']),past=past)


def enqueue_page(db, case_id, kind, *, past=False, priority=False, refresh=False):
    if past:
        if kind != 'result': raise ValueError('Past evidence requires a result page')
        db.execute('INSERT OR IGNORE INTO past_cases VALUES(?)',(case_id,))
    current = current_page(db,case_id,kind)
    route_changed = current is not None and current['url'] != page_url(db,case_id,kind)
    refresh = refresh or route_changed
    if not refresh and current and not db.execute('SELECT 1 FROM pending_pages WHERE case_id=? AND kind=?',(case_id,kind)).fetchone():
        return
    db.execute('''INSERT INTO pending_pages(case_id,kind,priority,refresh) VALUES(?,?,?,?)
        ON CONFLICT(case_id,kind) DO UPDATE SET
        priority=max(priority,excluded.priority),refresh=max(refresh,excluded.refresh)''',
        (case_id,kind,int(priority),int(refresh)))
    # If a notice is prioritized, resolve any already queued result first.
    db.execute("""UPDATE pending_pages SET priority=1 WHERE case_id=? AND kind='result'
        AND EXISTS(SELECT 1 FROM pending_pages WHERE case_id=? AND kind='notice' AND priority=1)""",(case_id,case_id))


def record_feed(db, url, raw, kind):
    try:
        items = feed_items(raw, kind)
    except (ET.ParseError, ValueError) as exc:
        with db:
            source_id = record_source(db,'rss_rejection',url,raw,scope=kind)
            event(db,'rss',url,'rejected',f'source_id={source_id}; {exc}')
        raise
    refs = list(dict.fromkeys((case_id,k) for case_id,k,_ in items))
    with db:
        source_id = record_source(db,'rss',url,raw,scope=kind)
        record_refs(db, source_id, items)
        event(db,'rss',url,'stored',f'{len(items)} items')
        for case_id,k in refs:
            fp = digest(json.dumps(sorted(xml for i,j,xml in items if (i,j)==(case_id,k)),ensure_ascii=False).encode())
            old = db.execute('SELECT fingerprint FROM rss_items WHERE case_id=? AND kind=?',(case_id,k)).fetchone()
            checked = db.execute('SELECT checked_at FROM pages WHERE case_id=? AND kind=?',(case_id,k)).fetchone()
            queued = db.execute('SELECT 1 FROM pending_pages WHERE case_id=? AND kind=?',(case_id,k)).fetchone()
            stale = not checked or datetime.fromisoformat(checked[0]) <= datetime.now(timezone.utc)-timedelta(hours=24)
            if not old or old[0]!=fp or stale or queued:
                enqueue_page(db,case_id,k,past=k=='result' and any(result_mode(rss_metadata(xml).get('link',''))=='2' for i,j,xml in items if (i,j)==(case_id,k)),priority=True,refresh=True)
            db.execute('INSERT INTO rss_items VALUES(?,?,?) ON CONFLICT(case_id,kind) DO UPDATE SET fingerprint=excluded.fingerprint',(case_id,k,fp))
    return refs


def save_page(db, data, *, priority=False, refresh=False, source_id=None):
    payload = json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    fingerprint = digest(payload.encode())
    stamp = now()
    case_id,kind = data['id'],data['kind']
    with db:
        if kind=='result' and result_mode(data['url'])=='2':
            db.execute('INSERT OR IGNORE INTO past_cases VALUES(?)',(case_id,))
        current = db.execute('SELECT fingerprint,revision_id FROM pages JOIN revisions USING(revision_id) WHERE pages.case_id=? AND pages.kind=?',(case_id,kind)).fetchone()
        changed = not current or current[0] != fingerprint
        if changed:
            revision = db.execute('INSERT INTO revisions(case_id,kind,observed_at,fingerprint,snapshot) VALUES(?,?,?,?,?)',(case_id,kind,stamp,fingerprint,payload)).lastrowid
            db.executemany('INSERT INTO documents VALUES(?,?,?,?,?,?)',[(revision,i,d['section'],d['label'],d['url'],d['declared_format']) for i,d in enumerate(data['documents'])])
            db.execute('INSERT INTO pages VALUES(?,?,?,?) ON CONFLICT(case_id,kind) DO UPDATE SET revision_id=excluded.revision_id,checked_at=excluded.checked_at',(case_id,kind,revision,stamp))
        else:
            revision = current[1]
            db.execute('UPDATE pages SET checked_at=? WHERE case_id=? AND kind=?',(stamp,case_id,kind))
        if source_id is not None:
            db.execute('INSERT OR IGNORE INTO page_observations VALUES(?,?)',(source_id,revision))
        for url in dict.fromkeys(d['url'] for d in data['documents'] if download_url(d['url'])):
            if refresh or not db.execute('SELECT 1 FROM document_assets WHERE url=?',(url,)).fetchone():
                db.execute('''INSERT INTO pending_documents(url,priority) VALUES(?,?)
                    ON CONFLICT(url) DO UPDATE SET priority=max(priority,excluded.priority)''',(url,int(priority)))
        if kind=='result' and data['related_notice']:
            enqueue_page(db,case_id,'notice',priority=priority,refresh=refresh)
        db.execute('DELETE FROM pending_pages WHERE case_id=? AND kind=?',(case_id,kind))
        event(db,'detail',f'{case_id} {kind}','updated' if changed else 'unchanged')
    return changed


def document_declarations(db, url, observed_at):
    """Reconstruct declarations visible at the observation, not today's labels."""
    rows = db.execute('''SELECT DISTINCT d.declared_format
        FROM documents d JOIN revisions r USING(revision_id)
        WHERE d.url=? AND d.declared_format IS NOT NULL AND r.observed_at<=?
        AND NOT EXISTS (
            SELECT 1 FROM revisions newer
            WHERE newer.case_id=r.case_id AND newer.kind=r.kind
              AND newer.observed_at<=?
              AND (newer.observed_at>r.observed_at OR
                   (newer.observed_at=r.observed_at AND newer.revision_id>r.revision_id)))''',
        (url, observed_at, observed_at))
    return {row[0] for row in rows}
