"""CSV export contract; all inputs are synthetic."""
import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from pcm import cli, database, parser
from test_core import ID, U, R, HTML, RESULT


class CsvExport(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.path = self.root / 'pcm.sqlite3'
        self.output = self.root / 'export' / 'csv'
        self.db = database.connect(self.path)
        self.addCleanup(self.db.close)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def run_csv(self, output=None, db=None):
        return cli.main(['csv', str(output or self.output), '--db', str(db or self.path)])

    def feed(self, url, kind, title, description):
        from rss_fixture import feed
        raw = feed(url,kind=kind,title=title,description=description)
        database.record_feed(self.db, parser.FEEDS[kind], raw, kind)

    def rows(self, name):
        path = self.output / name
        self.assertTrue(path.read_bytes().startswith(b'\xef\xbb\xbf'))
        with path.open(encoding='utf-8-sig', newline='') as file:
            return list(csv.DictReader(file))

    def test_empty_headers(self):
        self.assertEqual(self.run_csv(), 0)
        self.assertEqual({p.name for p in self.output.iterdir()}, {'cases.csv','rss.csv','pages.csv','documents.csv','references.csv'})
        for file in self.output.iterdir():
            self.assertTrue(file.read_text(encoding='utf-8-sig').startswith('案件番号,kind,'))
            self.assertEqual(self.rows(file.name), [])

    def test_source_names_values_and_links(self):
        self.feed(U, 'notice', 'RSS題名', '案の公示日：2026/09/01<br>カテゴリー：試験')
        html = HTML.replace('</table>', '<tr><th>カテゴリー</th><td>甲<br>乙</td></tr><tr><th>独自項目</th><td>値, "引用"</td></tr></table>')
        database.save_page(self.db, parser.parse_detail(html,U,ID,'notice'))
        database.save_page(self.db, parser.parse_detail(RESULT,R,ID,'result'))
        self.assertEqual(self.run_csv(), 0)
        notice, result = self.rows('cases.csv')
        self.assertEqual(notice['案の公示日'],'2026/09/01')
        self.assertEqual((notice['案件番号'],notice['kind'],notice['案件名'],notice['カテゴリー'],notice['独自項目']), (ID,'notice','案件の題名','甲\n乙','値, "引用"'))
        self.assertEqual(notice['結果の公示日'], '')
        self.assertEqual(result['結果の公示日'], '2026年9月30日')
        doc, = self.rows('documents.csv')
        self.assertEqual((doc['案件番号'],doc['section'],doc['label'],doc['url']), (ID,'命令などの案','案',parser.BASE+'/pcm/download?seqNo=0000000001'))
        refs = self.rows('references.csv')
        self.assertEqual([(r['kind'],r['role']) for r in refs], [('notice','external'),('result','case')])

    def test_latest_rss_and_rss_only_case(self):
        self.feed(U,'notice','初回','案の公示日：2026/09/01')
        self.feed(U,'notice','最新','案の公示日：2026/09/02')
        self.feed(R,'result','結果RSS','提出意見数：123')
        self.assertEqual(self.run_csv(),0)
        rows = self.rows('cases.csv')
        self.assertEqual([(r['kind'],r['案件名']) for r in rows], [('notice','最新'),('result','結果RSS')])
        self.assertEqual(self.rows('documents.csv'),[])

    def test_latest_detail_only(self):
        database.save_page(self.db, parser.parse_detail(HTML,U,ID,'notice'))
        updated = HTML.replace('案件の題名','新しい題名').replace('<a href="/pcm/download?seqNo=0000000001">案</a>','')
        database.save_page(self.db, parser.parse_detail(updated,U,ID,'notice'))
        self.assertEqual(self.run_csv(),0)
        self.assertEqual(self.rows('cases.csv')[0]['案件名'],'新しい題名')
        self.assertEqual(self.rows('documents.csv'),[])

    def test_no_write_or_network(self):
        self.feed(U,'notice','題名','')
        before = self.db.serialize()
        with patch('pcm.cli.Client', side_effect=AssertionError('network')):
            self.assertEqual(self.run_csv(),0)
        self.assertEqual(self.db.serialize(),before)

    def test_existing_output_and_missing_database(self):
        self.output.mkdir(parents=True)
        original = self.output / 'cases.csv'
        original.write_bytes(b'keep')
        self.assertEqual(self.run_csv(),1)
        self.assertEqual(original.read_bytes(),b'keep')
        missing = self.root / 'missing.sqlite3'
        self.assertEqual(self.run_csv(self.root/'other',missing),1)
        self.assertFalse(missing.exists())
        self.assertFalse((self.root/'other').exists())
