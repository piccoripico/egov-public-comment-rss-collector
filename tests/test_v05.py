from listing_fixture import listing_html
from pcm.parser import list_occurrences
import tempfile
from contextlib import closing
import unittest
from pathlib import Path
from pcm import collector, database, parser
import list_audit_fixture as crawl
from test_core import ID, U, HTML
from test_review import FakeClient, rss

class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = database.connect(Path(self.tmp.name)/'db')
        self.addCleanup(self.db.close)
        self.doc = parser.BASE+'/pcm/download?seqNo=0000000001'
    def count(self, table):
        return self.db.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def test_list_enqueues(self):
        crawl.record_list(self.db,crawl.list_url('past'),'past',1,listing_html([ID],'past'),f'案件番号{ID}')
        row=self.db.execute('SELECT * FROM pending_pages').fetchone()
        self.assertEqual((row['case_id'],row['kind']),(ID,'result'))
    def test_checkpoint_atomicity_and_scope(self):
        text=f'案件番号{ID}'
        for tab in ('result','past'):
            crawl.record_list(self.db,parser.BASE+'/pcm/list',tab,1,listing_html(list_occurrences(text),tab),text,count=101)
        self.assertEqual(self.count('sources'),2)
        self.assertEqual(self.count('crawl_progress'),2)
        from unittest.mock import patch
        with patch('list_audit_fixture.enqueue_page',side_effect=RuntimeError('interrupted')):
            with self.assertRaises(RuntimeError):
                crawl.record_list(self.db,parser.BASE+'/pcm/list','result',2,listing_html(list_occurrences(text),'result'),text,count=101,complete=True)
        self.assertEqual(self.count('sources'),2)
        self.assertEqual(self.db.execute("select page_number from crawl_progress where tab='result'").fetchone()[0],1)
    def test_old_db_rejected_without_modification(self):
        import sqlite3
        path=Path(self.tmp.name)/'old.db'
        with closing(sqlite3.connect(path)) as old:
            with old: old.execute('create table pages(x)')
        before=path.read_bytes()
        with self.assertRaisesRegex(ValueError,'Unsupported DB schema'): database.connect(path)
        self.assertEqual(path.read_bytes(),before)
    def test_writer_lock(self):
        from pcm.cli import writer_lock
        path=Path(self.tmp.name)/'other'
        with writer_lock(path):
            with self.assertRaises(OSError):
                with writer_lock(path): pass
        with writer_lock(path): pass

    def test_latest_discovery_updates_route(self):
        with self.db:
            database.enqueue_page(self.db,ID,'result',priority=True,refresh=True)
            database.enqueue_page(self.db,ID,'result',past=True)
        row=self.db.execute('SELECT priority,refresh FROM pending_pages').fetchone()
        self.assertEqual(tuple(row),(1,1))
        self.assertEqual(self.db.execute('SELECT case_id FROM past_cases').fetchone()[0],ID)
    def test_feed_atomic_registration(self):
        from unittest.mock import patch
        with patch('pcm.database.enqueue_page',side_effect=RuntimeError('interrupted')):
            with self.assertRaises(RuntimeError): database.record_feed(self.db,parser.FEEDS['notice'],rss(U),'notice')
        self.assertEqual(self.count('sources'),0)
        self.assertEqual(self.count('source_refs'),0)
        self.assertEqual(self.count('pending_pages'),0)
