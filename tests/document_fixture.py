"""Synthetic offline archived-document fixture creation for audit tests."""
from pcm.database import digest, document_declarations, event
from pcm.parser import download_url, detect_document
from pcm import database

def now():
    return database.now()

class DocumentRejected(ValueError):
    """A complete response was rejected and its evidence committed."""

def save_document(db, url, body, media, filename=None):
    if not download_url(url):
        raise ValueError(f'Not a download URL: {url}')
    sha, stamp = digest(body), now()
    declared = document_declarations(db, url, stamp)
    try:
        detected = detect_document(body,media,url,declared,filename)
    except ValueError as exc:
        with db:
            db.execute('INSERT OR IGNORE INTO blobs VALUES(?,?)',(sha,body))
            db.execute('INSERT INTO document_rejections(url,observed_at,sha256,media_type,filename,reason) VALUES(?,?,?,?,?,?)',(url,stamp,sha,media,filename,str(exc)))
            db.execute('UPDATE pending_documents SET error=? WHERE url=?',(str(exc),url))
            event(db,'document',url,'failed',str(exc))
        raise DocumentRejected(str(exc)) from exc
    with db:
        current = db.execute('SELECT sha256,media_type,detected_format,filename FROM document_assets JOIN document_revisions USING(revision_id) WHERE document_assets.url=?',(url,)).fetchone()
        changed = current is None or tuple(current)!=(sha,media,detected,filename)
        if changed:
            db.execute('INSERT OR IGNORE INTO blobs VALUES(?,?)',(sha,body))
            revision=db.execute('INSERT INTO document_revisions(url,observed_at,sha256,media_type,detected_format,filename,size) VALUES(?,?,?,?,?,?,?)',(url,stamp,sha,media,detected,filename,len(body))).lastrowid
            db.execute('INSERT INTO document_assets VALUES(?,?,?) ON CONFLICT(url) DO UPDATE SET revision_id=excluded.revision_id,checked_at=excluded.checked_at',(url,revision,stamp))
        else:
            db.execute('UPDATE document_assets SET checked_at=? WHERE url=?',(stamp,url))
        db.execute('DELETE FROM pending_documents WHERE url=?',(url,))
        event(db,'document',url,'updated' if changed else 'unchanged')
    return changed
