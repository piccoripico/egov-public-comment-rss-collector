import detail_fixture
from listing_fixture import listing_html
from pcm.parser import list_occurrences
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from pcm import collector, database, parser
import list_audit_fixture as crawl
from test_core import ID, U, HTML, RESULT
from test_review import FakeClient, rss, R, ARCHIVE

class V03(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = database.connect(Path(self.tmp.name)/'db')
        self.addCleanup(self.db.close)

    def test_rss_original_and_duplicate_items(self):
        from rss_fixture import feed
        raw = feed(U,U,title='Title',extra='<extra>metadata</extra>')
        refs = database.record_feed(self.db, parser.FEEDS['notice'], raw, 'notice')
        self.assertEqual(refs, [(ID,'notice')])
        self.assertEqual(self.db.execute('select count(*) from source_refs').fetchone()[0],2)
        self.assertEqual(self.db.execute('select body from sources join blobs using(sha256)').fetchone()[0],raw)
        database.record_feed(self.db,parser.FEEDS['notice'],raw,'notice')
        self.assertEqual(self.db.execute('select count(*) from sources').fetchone()[0],1)

    def test_failed_detail_preserves_original(self):
        raw=HTML.replace(ID,'999999999').encode()
        with self.assertRaises(ValueError): detail_fixture.retrieve_page(self.db,FakeClient({U:raw}),ID,'notice')
        self.assertEqual(self.db.execute('select body from sources join blobs using(sha256)').fetchone()[0],raw)
        self.assertEqual(self.db.execute('select count(*) from pages').fetchone()[0],0)


    def test_list_duplicate_occurrences(self):
        text=f'案件一覧\n20件\n案件番号{ID}\n農業\n案件番号{ID}\n環境保全'
        crawl.record_list(self.db,crawl.list_url('past'),'past',1,listing_html(list_occurrences(text),'past'),text)
        self.assertEqual(self.db.execute('select count(*) from source_refs').fetchone()[0],2)
        self.assertEqual(self.db.execute('select visible_text from sources').fetchone()[0],text)

    def test_past_route(self):
        url=parser.case_url(ID,'result',past=True)
        self.assertIn('Mode=2',url)
        self.assertEqual(parser.case_ref(url),(ID,'result'))
        self.assertIn('bMode=2',parser.case_url(ID,'notice',archive=True,past=True))


    def test_source_export(self):
        from pcm.cli import main
        import json
        raw=rss(U)
        database.record_feed(self.db,parser.FEEDS['notice'],raw,'notice')
        source_id=self.db.execute('select source_id from sources').fetchone()[0]
        out=Path(self.tmp.name)/'export'
        self.assertEqual(main(['source',str(source_id),str(out),'--db',str(Path(self.tmp.name)/'db')]),0)
        self.assertEqual((out/f'source-{source_id}'/'original.xml').read_bytes(),raw)
        metadata=json.loads((out/f'source-{source_id}'/'metadata.json').read_text(encoding='utf-8'))
        self.assertEqual(metadata['refs'][0]['case_id'],ID)
        self.assertEqual(metadata['refs'][0]['metadata']['title'],'試験案件')
