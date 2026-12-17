"""Reparse stored RSS in a new database, without modifying the input."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pcm.cli import writer_lock, backup, run_record
from pcm.database import connect, digest, event
from pcm.parser import FEEDS, feed_items, rss_metadata
from pcm.verify import verify


def reparse_sources(db):
    """Regenerate accepted RSS metadata; keep rejected originals unchanged."""
    sources = items = 0
    for sid,scope,url,sha,body in db.execute("SELECT source_id,scope,url,sha256,body FROM sources JOIN blobs USING(sha256) WHERE category='rss'"):
        if FEEDS.get(scope)!=url or digest(body)!=sha:
            raise ValueError(f'Invalid RSS source: {sid}')
        refs = feed_items(body,scope)
        existing = [tuple(row) for row in db.execute('SELECT position,case_id,kind,item_xml FROM source_refs WHERE source_id=? ORDER BY position',(sid,))]
        if existing != [(i,*ref) for i,ref in enumerate(refs)]:
            raise ValueError(f'RSS reference identity mismatch: {sid}')
        for position, (_,_,xml) in enumerate(refs):
            db.execute('UPDATE source_refs SET metadata=? WHERE source_id=? AND position=?',(json.dumps(rss_metadata(xml),ensure_ascii=False),sid,position))
            items += 1
        sources += 1
    return sources, items


def reparse(input_path, output_path):
    input_path, output_path = Path(input_path).resolve(), Path(output_path).resolve()
    if not input_path.is_file():
        raise FileNotFoundError(input_path)
    if output_path.exists():
        raise FileExistsError(output_path)
    with writer_lock(input_path), closing(connect(input_path,readonly=True)) as source:
        backup(source, output_path)
    try:
        with closing(connect(output_path)) as db, run_record(db,argparse.Namespace(command='reparse-rss',input=input_path,output=output_path)):
            with db:
                db.execute('BEGIN IMMEDIATE')
                sources, items = reparse_sources(db)
                report = verify(db)
                if not report['passed']:
                    raise ValueError('Verification failed: '+json.dumps(report['errors'],ensure_ascii=False))
                event(db,'rss-reparse','','completed',f'{sources} sources; {items} items')
        return {'sources':sources,'items':items,'verification':report}
    except BaseException:
        for suffix in ('','-wal','-shm','-journal'):
            Path(str(output_path)+suffix).unlink(missing_ok=True)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(reparse(args.input,args.output),ensure_ascii=False,indent=2))
    except Exception as exc:
        print(f'ERROR: {exc}',file=sys.stderr)
        sys.exit(1)
