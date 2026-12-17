import detail_fixture
import document_fixture
import tempfile, unittest, json, io
from pathlib import Path
from contextlib import closing, redirect_stdout, redirect_stderr
from pcm import database, collector, parser, cli
import list_audit_fixture as crawl
from test_core import ID,U,R,HTML,RESULT
from test_review import FakeClient,rss
from listing_fixture import listing_html

class V09(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'db'; self.db=database.connect(self.path); self.addCleanup(self.db.close)
    def test_contact_labels(self):
        html=HTML.replace('</table>','<tr><th>問合せ先 （所管省庁・部局名等）</th><td>甲</td></tr></table>')
        key='問合せ先（所管省庁・部局名等）'
        self.assertEqual(parser.parse_detail(html,U,ID,'notice')['fields'][key],'甲')
        data=parser.rss_metadata('<item><description>問合せ先（所管省庁・部局名等）：甲&lt;br/&gt;Tel：03-1234-5678&lt;br/&gt;代表番号：03-1111-2222</description></item>')
        self.assertEqual(data['fields'],{key:'甲','電話番号':'03-1234-5678','代表番号':'03-1111-2222'})
    def test_verify_missing_does_not_create(self):
        p=self.path.with_name('missing')
        with redirect_stderr(io.StringIO()),redirect_stdout(io.StringIO()): self.assertNotEqual(cli.main(['verify','--db',str(p)]),0)
        self.assertFalse(p.exists())
    def test_verify_and_backup(self):
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.encode()}),ID,'notice')
        doc=parser.BASE+'/pcm/download?seqNo=0000000001'; document_fixture.save_document(self.db,doc,b'%PDF-1.7','application/pdf')
        out=self.path.with_name('backup')
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(['verify','--db',str(self.path)]),0)
            self.assertNotEqual(cli.main(['verify','--complete','--db',str(self.path)]),0)
            self.assertEqual(cli.main(['backup',str(out),'--db',str(self.path)]),0)
            self.assertEqual(cli.main(['verify','--db',str(out)]),0)
            self.assertNotEqual(cli.main(['backup',str(out),'--db',str(self.path)]),0)
            with self.db: self.db.execute("UPDATE blobs SET body=x'00' WHERE sha256=?",(database.digest(b'%PDF-1.7'),))
            self.assertNotEqual(cli.main(['verify','--db',str(self.path)]),0)
            self.assertEqual(cli.main(['verify','--db',str(out)]),0)
    def test_verify_metadata_and_unqueued(self):
        from pcm.verify import verify
        crawl.record_list(self.db,crawl.list_url('past'),'past',1,listing_html([ID],'past'),f'案件番号{ID}',count=1,complete=True)
        self.assertTrue(verify(self.db)['passed'])
        with self.db: self.db.execute('DELETE FROM pending_pages')
        self.assertTrue(any('Unqueued discovered page' in e for e in verify(self.db)['errors']))
        with self.db: self.db.execute("UPDATE source_refs SET metadata='{}'")
        self.assertTrue(any('metadata mismatch' in e for e in verify(self.db)['errors']))
    def test_verify_complete_empty_scans(self):
        from pcm.verify import verify
        from types import SimpleNamespace
        for tab in crawl.TABS:
            html=listing_html([],tab); url=crawl.list_url(tab)
            with cli.run_record(self.db,SimpleNamespace(command='crawl',tab=tab,verify=False)):
                crawl.record_list(self.db,url,tab,1,html,'',count=0,complete=True)
            with cli.run_record(self.db,SimpleNamespace(command='crawl',tab=tab,verify=True)):
                crawl.verify_page(self.db,tab,1,'',url,html)
                crawl.mark_verified(self.db,tab)
        self.assertTrue(verify(self.db,complete=True)['passed'])
        with self.db: self.db.execute("DELETE FROM crawl_verification WHERE tab='past'")
        self.assertFalse(verify(self.db,complete=True)['passed'])
        self.assertTrue(verify(self.db)['passed'])
    def test_sqlite_full_preserves_queue(self):
        import sqlite3
        detail_fixture.retrieve_page(self.db,FakeClient({U:HTML.encode()}),ID,'notice')
        count=self.db.execute('PRAGMA page_count').fetchone()[0]
        self.db.execute(f'PRAGMA max_page_count={count}')
        doc=parser.BASE+'/pcm/download?seqNo=0000000001'
        with self.assertRaises(sqlite3.OperationalError) as err:
            document_fixture.save_document(self.db,doc,b'%PDF-1.7'+b'x'*1048576,'application/pdf')
        self.assertEqual(err.exception.sqlite_errorcode,sqlite3.SQLITE_FULL)
        self.assertEqual(self.db.execute('SELECT count(*) FROM pending_documents').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM document_assets').fetchone()[0],0)
        self.assertEqual(self.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
    def test_backup_rejects_writer(self):
        out=self.path.with_name('backup')
        with cli.writer_lock(self.path),redirect_stderr(io.StringIO()),redirect_stdout(io.StringIO()):
            self.assertNotEqual(cli.main(['backup',str(out),'--db',str(self.path)]),0)
        self.assertFalse(out.exists())
