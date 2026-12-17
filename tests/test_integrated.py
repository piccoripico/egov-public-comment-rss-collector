import csv
import io
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from pcm import cli, collector, database, parser
from test_core import ID, U, R, HTML, RESULT
from test_review import FakeClient, rss

class Integrated(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'db'
        self.db = database.connect(self.path)
        self.addCleanup(self.db.close)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def feed(self, url, kind, title, fields):
        from rss_fixture import feed
        xml = feed(url,kind=kind,title=title,description=fields)
        database.record_feed(self.db, parser.FEEDS[kind], xml, kind)

    def test_sync_only_rss(self):
        client = FakeClient({parser.FEEDS['notice']:rss(U), parser.FEEDS['result']:rss(R), U:HTML.encode(), R:RESULT.encode()})
        collector.sync(self.db, client)
        self.assertEqual(client.calls, list(parser.FEEDS.values()))
        self.assertEqual(self.db.execute('SELECT count(*) FROM pages').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM cases').fetchone()[0], 2)

    def test_union_and_priority(self):
        self.feed(U,'notice','RSS題名','案の公示日：2026/09/01<br>受付締切日時：2026/09/02 17:00')
        self.feed(R,'result','結果RSS','提出意見数：5')
        detail = HTML.replace('</table>','<tr><th>案の公示日</th><td>2026年9月3日</td></tr><tr><th>受付締切日時</th><td></td></tr></table>')
        database.save_page(self.db,parser.parse_detail(detail,U,ID,'notice'))
        other='999999998'
        database.save_page(self.db,parser.parse_detail(HTML.replace(ID,other),parser.case_url(other,'notice'),other,'notice'))
        rows=cli.case_view(self.db,ID)['cases']
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['title'],'案件の題名')
        self.assertEqual(rows[0]['fields']['案の公示日'],'2026年9月3日')
        self.assertEqual(rows[0]['fields']['受付締切日時'],'')
        self.assertEqual(rows[0]['fields']['根拠法令条項'],'法律第1条')
        self.assertEqual(rows[1]['title'],'結果RSS')
        self.assertEqual(rows[1]['fields']['提出意見数'],'5')
        self.assertEqual(self.db.execute('SELECT count(*) FROM cases').fetchone()[0],3)

    def test_mapping_and_read_only(self):
        self.feed(R,'result','結果RSS','命令等の公布日：2026/09/01<br>問合せ先（所管省庁・部局名等）：窓口<br>電話：03-0000-0000<br>代表番号：123')
        row=cli.case_view(self.db,ID)['cases'][0]
        self.assertEqual(row['fields']['問合せ先（所管省庁・部局名等）'],'窓口\n電話番号：03-0000-0000\n代表番号：123')
        self.assertNotIn('電話番号',row['fields'])
        self.assertEqual(row['fields']['命令等の公布日'],'2026/09/01')
        detail=RESULT.replace('</table>','<tr><th>対象が定められた日</th><td>2026年9月2日</td></tr></table>')
        database.save_page(self.db,parser.parse_detail(detail,R,ID,'result'))
        row=cli.case_view(self.db,ID)['cases'][0]
        self.assertNotIn('命令等の公布日',row['fields'])
        self.assertEqual(row['fields']['対象が定められた日'],'2026年9月2日')
        before=self.db.serialize()
        with closing(database.connect(self.path,readonly=True)) as read:
            self.assertEqual(read.execute('SELECT count(*) FROM cases').fetchone()[0],1)
        with self.assertRaises(sqlite3.ProgrammingError):
            read.execute('SELECT 1')
        self.assertEqual(self.db.serialize(),before)

    def test_csv_and_export_rss_only(self):
        self.feed(U,'notice','RSS題名','カテゴリー：試験')
        output=self.root/'csv'
        self.assertEqual(cli.main(['csv',str(output),'--db',str(self.path)]),0)
        self.assertEqual({p.name for p in output.iterdir()},{'cases.csv','rss.csv','pages.csv','documents.csv','references.csv'})
        with (output/'cases.csv').open(encoding='utf-8-sig') as stream:
            row,=csv.DictReader(stream)
        self.assertEqual(row['案件名'],'RSS題名')
        self.assertEqual(row['根拠法令条項'],'')
        self.assertEqual(row['カテゴリー'],'試験')
        self.assertEqual(cli.main(['export',ID,str(self.root/'export'),'--db',str(self.path)]),0)
        self.assertTrue((self.root/'export'/ID/'notice'/'metadata.json').exists())

    def test_reobserved_rss_and_detail_priority(self):
        self.feed(U,'notice','初回','案の公示日：2026/09/01')
        self.feed(U,'notice','変更','案の公示日：2026/09/02')
        self.feed(U,'notice','初回','案の公示日：2026/09/01')
        self.assertEqual(cli.case_view(self.db,ID)['cases'][0]['title'],'初回')
        database.save_page(self.db,parser.parse_detail(HTML,U,ID,'notice'))
        self.feed(U,'notice','新しいRSS','案の公示日：2026/09/04')
        row=cli.case_view(self.db,ID)['cases'][0]
        self.assertEqual(row['title'],'案件の題名')
        self.assertEqual(row['fields']['案の公示日'],'2026/09/04')
        self.assertEqual(row['fields']['根拠法令条項'],'法律第1条')
        out=io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(['list','--db',str(self.path)]),0)
        self.assertIn(ID+'\tnotice\t案件の題名',out.getvalue())
