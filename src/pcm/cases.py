"""Read-only projection of the two independent acquisition histories."""
import json

# A TEMP view works with database files, including read-only connections.
# All expressions are native SQLite, and no materialized case data is stored.
LATEST_RSS = """SELECT case_id,kind,metadata,source_id,last_seen FROM (
    SELECT case_id,kind,metadata,source_id,last_seen,
           ROW_NUMBER() OVER (PARTITION BY case_id,kind
               ORDER BY last_seen DESC,source_id DESC,position DESC) AS rank
    FROM source_refs JOIN sources USING(source_id) WHERE category='rss'
) WHERE rank=1"""

SQL = """CREATE TEMP VIEW cases AS
WITH rss AS (""" + LATEST_RSS + """
), detail AS (
    SELECT p.case_id,p.kind,p.revision_id,p.checked_at,r.snapshot
    FROM pages p JOIN revisions r USING(revision_id)
), keys AS (
    SELECT case_id,kind FROM rss UNION SELECT case_id,kind FROM detail
), joined AS (
    SELECT k.case_id,k.kind,r.source_id AS rss_source_id,r.last_seen AS rss_seen_at,
           d.revision_id AS detail_revision_id,d.checked_at AS detail_checked_at,
           COALESCE(json_extract(d.snapshot,'$.title'),json_extract(r.metadata,'$.title')) AS title,
           COALESCE(json_extract(d.snapshot,'$.url'),json_extract(r.metadata,'$.link')) AS url,
           json_extract(d.snapshot,'$.status') AS status,
           COALESCE(json_extract(r.metadata,'$.fields'),'{}') AS rf,
           COALESCE(json_extract(d.snapshot,'$.fields'),'{}') AS df
    FROM keys k LEFT JOIN rss r USING(case_id,kind) LEFT JOIN detail d USING(case_id,kind)
), contacts AS (
    SELECT *, CASE WHEN json_type(rf,'$."電話番号"') IS NOT NULL OR json_type(rf,'$."代表番号"') IS NOT NULL
        THEN json_set(json_remove(rf,'$."電話番号"','$."代表番号"'),
              '$."問合せ先（所管省庁・部局名等）"',
              ltrim(COALESCE(json_extract(rf,'$."問合せ先（所管省庁・部局名等）"'),'') ||
                CASE WHEN json_type(rf,'$."電話番号"') IS NOT NULL THEN char(10)||'電話番号：'||json_extract(rf,'$."電話番号"') ELSE '' END ||
                CASE WHEN json_type(rf,'$."代表番号"') IS NOT NULL THEN char(10)||'代表番号：'||json_extract(rf,'$."代表番号"') ELSE '' END,char(10)))
        ELSE rf END AS contact_fields
    FROM joined
), mapped AS (
    SELECT *, CASE WHEN json_type(df,'$."対象が定められた日"') IS NOT NULL
                      AND json_type(df,'$."命令等の公布日"') IS NULL
                      AND json_type(contact_fields,'$."命令等の公布日"') IS NOT NULL
        THEN json_remove(contact_fields,'$."命令等の公布日"')
        ELSE contact_fields END AS rss_fields
    FROM contacts
)
SELECT case_id,kind,title,url,status,
       json_remove(json_patch(rss_fields,df),'$."案件番号"') AS fields,
       rss_source_id,rss_seen_at,detail_revision_id,detail_checked_at
FROM mapped
"""


def rows(db, case_id=None, limit=None):
    sql = 'SELECT * FROM cases'
    params = []
    if case_id is not None:
        sql += ' WHERE case_id=?'
        params.append(case_id)
    if limit is not None:
        sql += " ORDER BY max(COALESCE(rss_seen_at,''),COALESCE(detail_checked_at,'')) DESC,case_id,kind LIMIT ?"
        params.append(limit)
    else:
        sql += ' ORDER BY case_id,kind'
    for row in db.execute(sql,params):
        data = dict(row)
        data['id'] = data.pop('case_id')
        data['fields'] = json.loads(data['fields'])
        yield data
