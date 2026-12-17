import detail_fixture
import document_fixture
from listing_fixture import listing_html
from pcm.parser import list_occurrences
import tempfile, unittest, json
from pathlib import Path
from unittest.mock import patch
from pcm import collector, database, parser
import list_audit_fixture as crawl
from pcm.cli import main, writer_lock
from test_core import HTML, ID, U
from test_review import FakeClient, rss

class Improvements(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'db'
        self.db=database.connect(self.path); self.addCleanup(self.db.close)
    def test_multi_cell(self):
        x=HTML.replace('</table>','<tr><th>追加</th><td>甲</td><td><a href="/pcm/download?seqNo=0000000002">乙</a></td></tr></table>')
        data=parser.parse_detail(x,U,ID,'notice')
        self.assertEqual(data['fields']['追加'],'甲\n乙')
        self.assertIn(parser.BASE+'/pcm/download?seqNo=0000000002',[d['url'] for d in data['documents']])
    def test_bad_document(self):
        for body,media in [(b'{"error":"bad"}','application/json'),(b'error','text/plain'),(b'error','application/pdf')]:
            with self.assertRaises(ValueError): document_fixture.save_document(self.db,parser.BASE+'/pcm/download?seqNo=0000000001',body,media)
    def test_unchanged_feed(self):
        raw=rss(U); database.record_feed(self.db,parser.FEEDS['notice'],raw,'notice')
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.encode()}),ID,'notice')
        database.record_feed(self.db,parser.FEEDS['notice'],raw,'notice')
        self.assertEqual(self.db.execute('SELECT count(*) FROM pending_pages').fetchone()[0],0)
    def test_failed_source(self):
        from pcm.cli import source_rows
        with self.assertRaises(ValueError): detail_fixture.retrieve_page(self.db,FakeClient({U:b'<h1>error</h1>'}),ID,'notice')
        self.assertEqual(len(source_rows(self.db,ID)),1)
    def test_reader_while_writer(self):
        with writer_lock(self.path): self.assertEqual(main(['status','--db',str(self.path)]),0)
    def test_page_observation_link(self):
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.encode()}),ID,'notice')
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.replace('</html>','<!-- changed --> </html>').encode()}),ID,'notice')
        rows=self.db.execute('SELECT source_id,revision_id FROM page_observations').fetchall()
        self.assertEqual(len(rows),2)
        self.assertEqual(len({r[1] for r in rows}),1)
    def test_rss_changes_and_staleness(self):
        raw=rss(U); database.record_feed(self.db,parser.FEEDS['notice'],raw,'notice')
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.encode()}),ID,'notice')
        from rss_fixture import feed
        newer=feed(U,title='updated')
        database.record_feed(self.db,parser.FEEDS['notice'],newer,'notice')
        self.assertEqual(self.db.execute('SELECT count(*) FROM pending_pages').fetchone()[0],1)
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.encode()}),ID,'notice')
        with self.db: self.db.execute("UPDATE pages SET checked_at='2000-01-01T00:00:00+00:00'")
        database.record_feed(self.db,parser.FEEDS['notice'],newer,'notice')
        self.assertEqual(self.db.execute('SELECT count(*) FROM pending_pages').fetchone()[0],1)
    def test_verify_listing_metadata_not_just_ids(self):
        text=f'案件番号{ID} 農業'
        crawl.record_list(self.db,crawl.list_url('past'),'past',1,listing_html(list_occurrences(text),'past'),text,count=1,complete=True)
        crawl.verify_page(self.db,'past',1,text,crawl.list_url('past'),listing_html([ID],'past'))
        with self.assertRaisesRegex(ValueError,'verification mismatch'):
            crawl.verify_page(self.db,'past',1,text,crawl.list_url('past'),listing_html([ID],'past').replace('農業','環境'))
    def test_unknown_row_and_outside_link(self):
        x=HTML.replace('</table>','</table><p><a href="/pcm/download?seqNo=0000000002">資料</a></p>')
        self.assertIn(parser.BASE+'/pcm/download?seqNo=0000000002',[r['url'] for r in parser.parse_detail(x,U,ID,'notice')['documents']])
        with self.assertRaises(ValueError): parser.parse_detail(HTML.replace('</table>','<tr><td>未知</td><td>甲</td><td>乙</td></tr></table>'),U,ID,'notice')
