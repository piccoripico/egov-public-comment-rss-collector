"""Export unified and source-specific cases and stored links."""
import csv
import json
from pathlib import Path
from .cases import rows, LATEST_RSS

IDENTITY = ('案件番号', 'kind')
PAGE = ('案件名', '案件URL', '募集状況')
LINK = ('section', 'label', 'url', 'declared_format')
FIELDS = (
    '案の公示日','受付開始日時','受付締切日時','結果の公示日','提出意見数',
    '命令等の公布日','対象が定められた日','カテゴリー','問合せ先（所管省庁・部局名等）',
    '定めようとする命令などの題名','根拠法令条項','行政手続法に基づく手続か',
    '意見提出が30日未満の場合その理由','意見募集要領（提出先を含む）','命令などの案',
    '関連資料、 その他','資料の入手方法','備考','提出意見を踏まえた案の修正の有無',
    '結果概要 提出意見 意見の考慮 結果・理由等','公募時の内容','その他',
    '行政手続法39条第4項各号のいずれかに該当することにより意見公募手続を実施しないで命令等を定めた場合にはその旨及びその理由',
    '意見公募手続を実施したにもかかわらず命令等を定めないこととした場合はその旨',
)


RSS_FIELDS = ('案の公示日','受付締切日時','結果の公示日','提出意見数',
              '命令等の公布日','カテゴリー','問合せ先（所管省庁・部局名等）',
              '電話番号','代表番号')


def with_fields(base, fields):
    for key,value in fields.items():
        if key in base and base[key] != value:
            raise ValueError(f'Conflicting CSV column: {key}')
        base[key] = value
    return base


def case_rows(db):
    for data in rows(db):
        yield with_fields({**identity(data),'案件名':data['title'],
                           '案件URL':data['url'],'募集状況':data['status']},data['fields'])


def rss_rows(db):
    for row in db.execute(LATEST_RSS + ' ORDER BY case_id,kind'):
        data = json.loads(row['metadata'])
        yield with_fields({'案件番号':row['case_id'],'kind':row['kind'],
                           '案件名':data.get('title'),'案件URL':data.get('link'),
                           'dc:date':data.get('date')},data['fields'])


def page_rows(db):
    for data in pages(db):
        yield with_fields({**identity(data),'案件名':data['title'],
                           '案件URL':data['url'],'募集状況':data['status']},data['fields'])


def pages(db):
    for row in db.execute('''SELECT snapshot FROM pages JOIN revisions USING(revision_id)
                             ORDER BY pages.case_id,pages.kind'''):
        yield json.loads(row['snapshot'])


def identity(data):
    return {'案件番号': data['id'], 'kind': data['kind']}


def link_rows(db, key):
    for data in pages(db):
        for link in data[key]:
            yield {**identity(data), **link}


def write_csv(path, columns, rows):
    with path.open('x', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: '\n'.join(value) if isinstance(value, list) else value
                             for key, value in row.items()})


def export_csv(db, directory):
    directory = Path(directory)
    tables = (
        ('cases.csv', IDENTITY + PAGE + FIELDS, lambda: case_rows(db)),
        ('rss.csv', IDENTITY + PAGE[:2] + ('dc:date',) + RSS_FIELDS, lambda: rss_rows(db)),
        ('pages.csv', IDENTITY + PAGE + FIELDS, lambda: page_rows(db)),
        ('documents.csv', IDENTITY + LINK, lambda: link_rows(db, 'documents')),
        ('references.csv', IDENTITY + LINK + ('role', 'onclick'), lambda: link_rows(db, 'references')),
    )
    directory.mkdir(parents=True, exist_ok=False)
    created = []
    try:
        for name, fixed, records in tables:
            columns = list(fixed)
            if name in ('cases.csv','rss.csv','pages.csv'):
                columns.extend(sorted({key for row in records() for key in row} - set(fixed)))
            path = directory / name
            created.append(path)
            write_csv(path, columns, records())
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        directory.rmdir()
        raise
