"""Store synthetic detail evidence for the offline audit tests."""
from urllib.error import HTTPError
from pcm.parser import parse_detail, detail_metadata
from pcm.database import record_source, record_refs, save_page, page_url

def retrieve_page(db, client, case_id, kind, *, priority=False, refresh=False):
    # Synthetic responses only: do not invoke a network client.
    from test_review import FakeClient
    if not isinstance(client, FakeClient):
        raise TypeError("Synthetic fixture required")
    url = page_url(db,case_id,kind)
    try:
        raw = client.responses[url]
        if isinstance(raw, Exception):
            raise raw
        with db:
            source_id = record_source(db,'detail',url,raw,scope=kind)
            db.execute('INSERT OR IGNORE INTO detail_requests VALUES(?,?,?)',(source_id,case_id,kind))
        data = parse_detail(raw,url,case_id,kind)
        with db:
            record_refs(db,source_id,[(case_id,kind,None)],[detail_metadata(raw)])
        changed = save_page(db,data,priority=priority,refresh=refresh,source_id=source_id)
    except HTTPError as exc:
        if exc.code in (401,403,429) or exc.code>=500:
            raise
        raise ValueError(f'{case_id} {kind} {url}: {exc}') from exc
    except ValueError as exc:
        raise ValueError(f'{case_id} {kind} {url}: {exc}') from exc
    print(f'{case_id} {kind}: {"updated" if changed else "unchanged"}',flush=True)
    return data

