import csv, json, tempfile, unittest
from pathlib import Path
from pcm import database, parser, csv_export
from pcm.verify import verify
from rss_fixture import feed
from test_core import ID,U,R,HTML

CONTACT='問合せ先（所管省庁・部局名等）'

class RssQuality(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=database.connect(self.root/'db.sqlite3'); self.addCleanup(self.db.close)
    def record(self, raw):
        return database.record_feed(self.db,parser.FEEDS['notice'],raw,'notice')
    def test_multiline(self):
        self.record(feed(U, description=CONTACT+'：架空局<br>架空課<br>00-0000-0000<br>Tel:00-1111-1111<br>代表番号：123<br>カテゴリー：甲<br>乙'))
        fields=json.loads(self.db.execute('select metadata from source_refs').fetchone()[0])['fields']
        self.assertEqual(fields,{CONTACT:'架空局\n架空課\n00-0000-0000','電話番号':'00-1111-1111','代表番号':'123','カテゴリー':['甲','乙']})
        unified=json.loads(self.db.execute('select fields from cases').fetchone()[0])
        self.assertEqual(unified[CONTACT],'架空局\n架空課\n00-0000-0000\n電話番号：00-1111-1111\n代表番号：123')
    def test_repeated_label(self):
        self.record(feed(U, description='電話：123<br>Tel：456'))
        fields=json.loads(self.db.execute('select metadata from source_refs').fetchone()[0])['fields']
        self.assertEqual(fields['電話番号'],'123\n456')
    def test_empty_invalid_and_valid(self):
        with self.assertRaises(ValueError): parser.feed_items(b'<rss/>','notice')
        self.assertEqual(parser.feed_items(feed(kind='notice'),'notice'),[])
    def test_missing_or_mismatched_structure(self):
        raw=feed(U)
        for bad in [raw.replace(b'<rdf:Seq>',b'<rdf:Bag>').replace(b'</rdf:Seq>',b'</rdf:Bag>'),raw.replace(b'<title>'+ '試験案件'.encode()+b'</title>',b''),raw.replace(b'<dc:date>2026-01-01T00:00:00Z</dc:date>',b''),raw.replace(b'<rdf:li ',b'<rdf:other '),raw.replace(b'<item rdf:about=',b'<item ignored='),raw.replace(b'<description></description>',b'<description></description><description/>')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError): parser.feed_items(bad,'notice')
    def test_missing_fingerprint(self):
        self.record(feed(U)); self.assertTrue(verify(self.db)['passed'])
        with self.db: self.db.execute('delete from rss_items')
        self.assertFalse(verify(self.db)['passed'])
    def test_wrong_fingerprint(self):
        self.record(feed(U)); self.record(feed(U,title='変更')); self.assertTrue(verify(self.db)['passed'])
        with self.db: self.db.execute("update rss_items set fingerprint='bad'")
        self.assertFalse(verify(self.db)['passed'])
    def test_source_csv(self):
        self.record(feed(U,title='RSS題名',description='カテゴリー：甲'))
        database.save_page(self.db,parser.parse_detail(HTML,U,ID,'notice'))
        csv_export.export_csv(self.db,self.root/'csv')
        def row(name):
            with (self.root/'csv'/name).open(encoding='utf-8-sig') as f: return next(csv.DictReader(f))
        self.assertEqual(row('rss.csv')['案件名'],'RSS題名')
        self.assertEqual(row('rss.csv')['dc:date'],'2026-01-01T00:00:00Z')
        self.assertEqual(row('pages.csv')['案件名'],'案件の題名')
        self.assertEqual(row('cases.csv')['案件名'],'案件の題名')
    def test_offline_reparse(self):
        import subprocess, sys
        from hashlib import sha256
        self.record(feed(U,description=CONTACT+'：架空局<br>架空課'))
        with self.db:
            meta=json.loads(self.db.execute('select metadata from source_refs').fetchone()[0]); meta['fields'][CONTACT]='架空局';meta['raw_lines']=['架空課']
            self.db.execute('update source_refs set metadata=?',(json.dumps(meta,ensure_ascii=False),))
        self.db.execute('pragma wal_checkpoint(truncate)')
        path=self.root/'db.sqlite3'; before=sha256(path.read_bytes()).hexdigest()
        target=self.root/'new.sqlite3'
        script=Path(__file__).resolve().parents[1]/'scripts/reparse_rss.py'
        result=subprocess.run([sys.executable,str(script),str(path),str(target)],capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(sha256(path.read_bytes()).hexdigest(),before)
        from contextlib import closing
        with closing(database.connect(target,readonly=True)) as db:
            self.assertTrue(verify(db)['passed'])
            self.assertEqual(json.loads(db.execute('select metadata from source_refs').fetchone()[0])['fields'][CONTACT],'架空局\n架空課')
    def test_reparse_rejects_corrupt_index_and_existing_output(self):
        import subprocess, sys
        from hashlib import sha256
        self.record(feed(U))
        with self.db:
            self.db.execute('delete from rss_items')
        self.db.execute('pragma wal_checkpoint(truncate)')
        path=self.root/'db.sqlite3'; before=sha256(path.read_bytes()).hexdigest()
        target=self.root/'new.sqlite3'
        script=Path(__file__).resolve().parents[1]/'scripts/reparse_rss.py'
        args=[sys.executable,str(script),str(path),str(target)]
        result=subprocess.run(args,capture_output=True,text=True,encoding='utf-8')
        self.assertNotEqual(result.returncode,0)
        self.assertIn('RSS latest fingerprint index mismatch',result.stderr)
        self.assertFalse(target.exists())
        self.assertEqual(sha256(path.read_bytes()).hexdigest(),before)
        target.write_bytes(b'keep')
        self.assertNotEqual(subprocess.run(args,capture_output=True).returncode,0)
        self.assertEqual(target.read_bytes(),b'keep')
