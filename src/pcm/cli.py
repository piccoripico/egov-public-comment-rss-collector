"""Command-line interface."""
import argparse
from contextlib import closing
import json
import mimetypes
from pathlib import Path
import sys
import os
import sqlite3
from contextlib import contextmanager, nullcontext
from . import __version__
from .client import Client
from .database import connect, now
from .cases import rows as case_rows
from .collector import sync
from .parser import ID_PATTERN, typed_fields


@contextmanager
def writer_lock(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True,exist_ok=True)
    with open(str(path)+'.lock','a+b') as file:
        file.seek(0)
        if os.name=='nt':
            import msvcrt
            if not file.read(1):
                file.write(b'0'); file.flush()
            file.seek(0)
            msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


@contextmanager
def run_record(db,args):
    with db:
        db.execute("UPDATE runs SET state='interrupted',error='Previous process ended without final record' WHERE state='running'")
        db.run_id=db.execute('INSERT INTO runs(command,arguments,started_at,state) VALUES(?,?,?,?)',
                             (args.command,json.dumps(vars(args),default=str,ensure_ascii=False),now(),'running')).lastrowid
    state,error='success',None
    try:
        yield
    except BaseException as exc:
        state='interrupted' if isinstance(exc,KeyboardInterrupt) else 'failed'
        error=str(exc)
        raise
    finally:
        with db: db.execute('UPDATE runs SET state=?,ended_at=?,error=? WHERE run_id=?',(state,now(),error,db.run_id))
        db.run_id=None


def pending_summary(db):
    return {table:dict(db.execute(f'SELECT count(*) AS total,count(error) AS failed FROM {table}').fetchone()) for table in ('pending_pages','pending_documents')}


def snapshot(db,raw):
    data=json.loads(raw)
    for doc in data['documents']:
        row=db.execute('SELECT sha256,media_type,detected_format,filename,size,checked_at FROM document_assets JOIN document_revisions USING(revision_id) WHERE document_assets.url=?',(doc['url'],)).fetchone()
        queued=db.execute('SELECT error FROM pending_documents WHERE url=?',(doc['url'],)).fetchone()
        doc.update(dict(row) if row else {'sha256':None,'media_type':None,'detected_format':None,'filename':None,'size':None,'checked_at':None})
        doc['download_status']='pending' if queued else 'stored' if row else 'missing'
        if queued: doc['error']=queued['error']
    return data


def case_data(db, row):
    row['typed_fields'] = typed_fields(row['fields'])
    if row['detail_revision_id'] is not None:
        raw = db.execute('SELECT snapshot FROM revisions WHERE revision_id=?',(row['detail_revision_id'],)).fetchone()[0]
        detail = snapshot(db,raw)
        row.update(documents=detail['documents'], references=detail['references'], related_notice=detail['related_notice'])
    else:
        row.update(documents=[], references=[], related_notice=None)
    return row


def case_view(db,case_id):
    cases = [case_data(db,row) for row in case_rows(db,case_id)]
    observations = []
    for row in db.execute('''SELECT source_id,category,scope,url,page_number,position,kind,first_seen,last_seen,metadata
        FROM source_refs JOIN sources USING(source_id) WHERE case_id=? ORDER BY last_seen DESC,source_id DESC,position''',(case_id,)):
        item = dict(row)
        item['metadata'] = json.loads(item['metadata']) if item['metadata'] is not None else None
        observations.append(item)
    if not cases and not observations:
        raise ValueError(f'Case not found: {case_id}')
    return {'id':case_id,'cases':cases,'observations':observations}


def status(db):
    counts={table:db.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('pages','revisions','document_assets','document_revisions','pending_pages','pending_documents')}
    counts['cases']=db.execute('SELECT count(*) FROM cases').fetchone()[0]
    counts['failed_pages']=db.execute('SELECT count(*) FROM pending_pages WHERE error IS NOT NULL').fetchone()[0]
    counts['failed_documents']=db.execute('SELECT count(*) FROM pending_documents WHERE error IS NOT NULL').fetchone()[0]
    counts['db_allocated_bytes']=db.execute('PRAGMA page_count').fetchone()[0]*db.execute('PRAGMA page_size').fetchone()[0]
    counts['latest_run'] = next((dict(r) for r in db.execute('SELECT * FROM runs ORDER BY run_id DESC LIMIT 1')),None)
    counts['crawl']=[dict(row) for row in db.execute('SELECT tab,total_rows,page_number,complete,refresh,verified_at FROM crawl_progress LEFT JOIN crawl_verification USING(tab) ORDER BY tab')]
    return counts


def export_case(db,case_id,directory):
    rows=list(case_rows(db,case_id))
    if not rows:
        raise ValueError(f'Case not found: {case_id}')
    root=Path(directory)/case_id
    root.mkdir(parents=True,exist_ok=False)
    for row in rows:
        data=case_data(db,row); target=root/data['kind']; target.mkdir(exist_ok=True)
        for i,doc in enumerate(data['documents'],1):
            sha=doc['sha256']
            if sha:
                ext={'ole':mimetypes.guess_extension(doc['media_type']) or '.bin','jpeg':'.jpg'}.get(doc['detected_format'],'.'+doc['detected_format'])
                filename=f'{i:03d}-{sha[:12]}{ext}'
                body=db.execute('SELECT body FROM blobs WHERE sha256=?',(sha,)).fetchone()[0]
                (target/filename).write_bytes(body)
                doc['file']=filename
        (target/'metadata.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(root)


def source_rows(db, case_id=None):
    sql = ('SELECT source_id,category,scope,url,page_number,sha256,first_seen,last_seen '
           'FROM sources')
    params = ()
    if case_id is not None:
        sql += ' WHERE EXISTS (SELECT 1 FROM source_refs WHERE source_refs.source_id=sources.source_id AND case_id=?) OR EXISTS (SELECT 1 FROM detail_requests WHERE detail_requests.source_id=sources.source_id AND case_id=?)'
        params = (case_id,case_id)
    return [dict(row) for row in db.execute(sql+' ORDER BY source_id',params)]


def export_source(db, source_id, directory):
    row = db.execute('SELECT sources.*,body FROM sources JOIN blobs USING(sha256) WHERE source_id=?', (source_id,)).fetchone()
    if row is None:
        raise ValueError(f'Source not found: {source_id}')
    metadata = dict(row)
    body = metadata.pop('body')
    text = metadata.pop('visible_text')
    metadata['refs'] = [dict(ref) for ref in db.execute('SELECT position,case_id,kind,item_xml,metadata FROM source_refs WHERE source_id=? ORDER BY position',(source_id,))]
    for ref in metadata['refs']:
        ref['metadata']=json.loads(ref['metadata']) if ref['metadata'] is not None else None
    metadata['requests']=[dict(r) for r in db.execute('SELECT case_id,kind FROM detail_requests WHERE source_id=?',(source_id,))]
    metadata['revisions']=[r[0] for r in db.execute('SELECT revision_id FROM page_observations WHERE source_id=?',(source_id,))]
    root = Path(directory)/f'source-{source_id}'
    root.mkdir(parents=True,exist_ok=False)
    filename = {'rss':'original.xml','rss_rejection':'original.bin'}.get(metadata['category'],'original.html')
    (root/filename).write_bytes(body)
    if metadata['category']=='list':
        (root/'visible.txt').write_text(text,encoding='utf-8')
    (root/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(root)


def backup(db, output):
    # Exclusive creation prevents overwriting the input or another backup.
    output = Path(output)
    with output.open('xb'):
        pass
    try:
        with closing(sqlite3.connect(output)) as target:
            db.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Backup integrity check failed')
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def main(argv=None):
    p=argparse.ArgumentParser(description='e-Gov Public Comment RSS Collector')
    p.add_argument('--version', action='version', version=__version__)
    common=argparse.ArgumentParser(add_help=False)
    common.add_argument('--db',type=Path,default=Path('data/pcm.sqlite3'))
    common.add_argument('--delay',type=float,default=2,help='minimum seconds between request starts (>=2)')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('sync',parents=[common],help='retrieve official RSS only')
    pending=sub.add_parser('pending',parents=[common],help='show queued and failed pages and documents')
    modes=pending.add_mutually_exclusive_group()
    modes.add_argument('--errors',action='store_true'); modes.add_argument('--all',action='store_true')
    logs=sub.add_parser('logs',parents=[common],help='show run history or events for one run')
    logs.add_argument('--run',type=int); logs.add_argument('--limit',type=int,default=100)
    rejected=sub.add_parser('rejections',parents=[common],help='list rejected document responses'); rejected.add_argument('--limit',type=int,default=100)
    rejection=sub.add_parser('rejection',parents=[common],help='export rejected response as inert binary'); rejection.add_argument('rejection_id',type=int); rejection.add_argument('directory',type=Path)
    sub.add_parser('status',parents=[common],help='show acquisition progress')
    v=sub.add_parser('verify',parents=[common],help='read-only database audit')
    acceptance=v.add_mutually_exclusive_group()
    acceptance.add_argument('--complete',action='store_true',help='audit complete list/detail evidence in an existing DB')
    acceptance.add_argument('--complete-archive',action='store_true',help='also audit all document bodies in an existing DB')
    b=sub.add_parser('backup',parents=[common],help='create a new consistent database backup'); b.add_argument('output',type=Path)
    l=sub.add_parser('list',parents=[common],help='list current cases from RSS and detail')
    l.add_argument('--limit',type=int,default=100)
    s=sub.add_parser('show',parents=[common],help='show current case JSON'); s.add_argument('id')
    e=sub.add_parser('export',parents=[common],help='export current metadata and document originals'); e.add_argument('id'); e.add_argument('directory',type=Path)
    c=sub.add_parser('csv',parents=[common],help='export current case information and links as CSV'); c.add_argument('directory',type=Path)
    sources=sub.add_parser('sources',parents=[common],help='list archived source captures'); sources.add_argument('--id')
    source=sub.add_parser('source',parents=[common],help='export archived source and references'); source.add_argument('source_id',type=int); source.add_argument('directory',type=Path)
    args=p.parse_args(argv)
    if getattr(args,'id',None) is not None and not ID_PATTERN.fullmatch(args.id):
        p.error('ID must contain exactly nine digits')
    if args.command in ('list','logs','rejections') and args.limit<1:
        p.error('--limit must be positive')
    try:
        writing=args.command == 'sync'
        if not writing and not args.db.exists():
            if args.command in ('verify','backup','csv'): raise ValueError('Database not found')
            with writer_lock(args.db), closing(connect(args.db)):
                pass
        with (writer_lock(args.db) if writing or args.command=='backup' else nullcontext()), closing(connect(args.db,readonly=not writing)) as db, (run_record(db,args) if writing else nullcontext()):
            if not writing and args.command!='backup': db.execute('BEGIN')
            if args.command=='sync': sync(db,Client(args.delay))
            elif args.command=='rejections': print(json.dumps([dict(r) for r in db.execute('SELECT * FROM document_rejections ORDER BY rejection_id DESC LIMIT ?',(args.limit,))],ensure_ascii=False,indent=2))
            elif args.command=='rejection':
                row=db.execute('SELECT document_rejections.*,body FROM document_rejections JOIN blobs USING(sha256) WHERE rejection_id=?',(args.rejection_id,)).fetchone()
                if row is None: raise ValueError('Rejection not found')
                meta=dict(row); body=meta.pop('body'); target=args.directory/f'rejection-{args.rejection_id}'; target.mkdir(parents=True,exist_ok=False)
                (target/'response.bin').write_bytes(body); (target/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8'); print(target)
            elif args.command=='verify':
                from .verify import verify
                result=verify(db,complete=args.complete,complete_archive=args.complete_archive)
                print(json.dumps(result,ensure_ascii=False,indent=2))
                return 0 if result['passed'] else 1
            elif args.command=='backup':
                backup(db,args.output); print(args.output)
            elif args.command=='status': print(json.dumps(status(db),ensure_ascii=False,indent=2))
            elif args.command=='pending':
                data=pending_summary(db) if not (args.errors or args.all) else {table:[dict(row) for row in db.execute('SELECT * FROM '+table+(' WHERE error IS NOT NULL' if args.errors else '')+' ORDER BY rowid')] for table in ('pending_pages','pending_documents')}
                print(json.dumps(data,ensure_ascii=False,indent=2))
            elif args.command=='logs':
                rows=db.execute('SELECT * FROM runs ORDER BY run_id DESC LIMIT ?',(args.limit,)) if args.run is None else db.execute('SELECT * FROM run_events WHERE run_id=? ORDER BY event_id DESC LIMIT ?',(args.run,args.limit))
                print(json.dumps([dict(row) for row in rows],ensure_ascii=False,indent=2))
            elif args.command=='list':
                for x in case_rows(db,limit=args.limit):
                    print(f'{x["id"]}\t{x["kind"]}\t{x["title"] or ""}')
            elif args.command=='show':
                print(json.dumps(case_view(db,args.id),ensure_ascii=False,indent=2))
            elif args.command=='sources':
                print(json.dumps(source_rows(db,args.id),ensure_ascii=False,indent=2))
            elif args.command=='csv':
                from .csv_export import export_csv
                export_csv(db,args.directory); print(args.directory)
            elif args.command=='source': export_source(db,args.source_id,args.directory)
            else: export_case(db,args.id,args.directory)
        return 0
    except Exception as exc:
        print(f'ERROR: {exc}',file=sys.stderr); return 1
    except KeyboardInterrupt:
        print('Interrupted; completed case transactions preserved.',file=sys.stderr); return 130

if __name__=='__main__':
    raise SystemExit(main())
