import document_fixture
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from pcm import cli, database, parser
import list_audit_fixture as crawl
from pcm.verify import verify
from test_core import ID, U, HTML
from test_review import FakeClient
from listing_fixture import listing_html
from detail_fixture import retrieve_page


class V011(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = database.connect(Path(tmp.name) / 'db')
        self.addCleanup(self.db.close)

    def scan(self, tab='notice', verify_scan=False):
        args = SimpleNamespace(command='crawl', tab=tab, verify=verify_scan)
        html = listing_html([], tab)
        url = crawl.list_url(tab)
        with cli.run_record(self.db, args):
            if verify_scan:
                crawl.verify_page(self.db, tab, 1, '', url, html)
                crawl.mark_verified(self.db, tab)
            else:
                crawl.record_list(self.db, url, tab, 1, html, '', count=0, complete=True)

    def test_verification_flag_without_evidence(self):
        self.scan()
        crawl.mark_verified(self.db, 'notice')
        self.assertFalse(verify(self.db)['passed'])

    def test_verification_evidence(self):
        self.scan()
        self.scan(verify_scan=True)
        self.assertTrue(verify(self.db)['passed'])
        with self.db:
            self.db.execute("UPDATE run_events SET message='source_id=9999' WHERE outcome='verified'")
        self.assertFalse(verify(self.db)['passed'])

    def test_missing_verification_event(self):
        self.scan()
        self.scan(verify_scan=True)
        with self.db:
            self.db.execute("DELETE FROM run_events WHERE outcome='verified'")
        self.assertFalse(verify(self.db)['passed'])

    def test_document_declaration_conflict(self):
        url = parser.BASE + '/pcm/download?seqNo=0000000001'
        html = HTML.replace('>案</a>', '>案</a><span class="egovui-badge">PDF</span>')
        html = html.replace('<a href="/pcm/download?seqNo=0000000001">案</a><span class="egovui-badge">PDF</span>', '<span><a href="/pcm/download?seqNo=0000000001">案</a><span class="egovui-badge">PDF</span></span>')
        retrieve_page(self.db, FakeClient({U:html.encode()}), ID, 'notice')
        body = b'GIF89a' + b'test'
        stamp = database.now()
        with self.db:
            self.db.execute('INSERT INTO blobs VALUES(?,?)', (database.digest(body), body))
            rid = self.db.execute('INSERT INTO document_revisions(url,observed_at,sha256,media_type,detected_format,filename,size) VALUES(?,?,?,?,?,?,?)', (url,stamp,database.digest(body),'image/gif','gif','a.gif',len(body))).lastrowid
            self.db.execute('INSERT INTO document_assets VALUES(?,?,?)', (url,rid,stamp))
            self.db.execute('DELETE FROM pending_documents')
        self.assertFalse(verify(self.db)['passed'])

    def test_download_identity(self):
        self.assertTrue(parser.download_url(parser.BASE+'/pcm/download?seqNo=0000000001'))
        for query in ('garbage=1','seqNo=1','seqNo=0000000001&seqNo=0000000002','seqNo=0000000001&x=1','seqNo=0000000001#x','seqNo=１２３４５６７８９０'):
            with self.subTest(query=query):
                self.assertFalse(parser.download_url(parser.BASE+'/pcm/download?'+query))

    def test_historical_declaration_not_replaced_by_current(self):
        url = parser.BASE + '/pcm/download?seqNo=0000000001'
        def html_for(label):
            return HTML.replace('<a href="/pcm/download?seqNo=0000000001">案</a>', f'<span><a href="/pcm/download?seqNo=0000000001">案</a><span class="egovui-badge">{label}</span></span>')
        from unittest.mock import patch
        with patch('pcm.database.now',return_value='2026-01-01T00:00:00+00:00'):
            retrieve_page(self.db,FakeClient({U:html_for('PDF').encode()}),ID,'notice')
        with patch('pcm.database.now',return_value='2026-01-02T00:00:00+00:00'):
            document_fixture.save_document(self.db,url,b'%PDF-1.7','application/pdf','a.pdf')
        with patch('pcm.database.now',return_value='2026-01-03T00:00:00+00:00'):
            retrieve_page(self.db,FakeClient({U:html_for('GIF').encode()}),ID,'notice',refresh=True)
        self.assertTrue(verify(self.db)['passed'])
        self.assertEqual(database.document_declarations(self.db,url,'2026-01-02T00:00:00+00:00'),{'PDF'})
        self.assertEqual(database.document_declarations(self.db,url,'2026-01-03T00:00:00+00:00'),{'GIF'})

    def test_stored_event_missing(self):
        self.scan()
        self.scan(verify_scan=True)
        with self.db:
            self.db.execute("DELETE FROM run_events WHERE outcome='stored'")
        self.assertFalse(verify(self.db)['passed'])

    def test_other_tab_failure_does_not_erase_completed_evidence(self):
        self.scan()
        args = SimpleNamespace(command='crawl',tab='all',verify=True)
        with self.assertRaises(ValueError):
            with cli.run_record(self.db,args):
                crawl.verify_page(self.db,'notice',1,'',crawl.list_url('notice'),listing_html([],'notice'))
                crawl.mark_verified(self.db,'notice')
                raise ValueError('result: mismatch')
        result = verify(self.db)
        self.assertTrue(result['passed'])
        self.assertNotIn('notice',result['coverage']['unverified_tabs'])

    def test_invalid_download_link_outside_table(self):
        html = HTML.replace('</html>','<a href="/pcm/download?garbage=1">資料</a></html>')
        with self.assertRaisesRegex(ValueError,'Invalid download link'):
            parser.parse_detail(html,U,ID,'notice')

    def test_verification_pages_in_order(self):
        tab = 'past'
        url = crawl.list_url(tab)
        pages = [list(map(lambda i:f'{i:09d}',range(100))), ['000000100']]
        for verifying in (False,True):
            with cli.run_record(self.db,SimpleNamespace(command='crawl',tab=tab,verify=verifying)):
                for number,ids in enumerate(pages,1):
                    html = listing_html(ids,tab)
                    text = '\n'.join('案件番号'+i for i in ids)
                    if verifying:
                        crawl.verify_page(self.db,tab,number,text,url,html)
                    else:
                        crawl.record_list(self.db,url,tab,number,html,text,count=101,complete=number==2)
                if verifying:
                    crawl.mark_verified(self.db,tab)
        self.assertTrue(verify(self.db)['passed'])
        with self.db:
            self.db.execute("UPDATE run_events SET target=CASE target WHEN 'past:1' THEN 'past:2' ELSE 'past:1' END WHERE outcome='verified'")
        self.assertFalse(verify(self.db)['passed'])
