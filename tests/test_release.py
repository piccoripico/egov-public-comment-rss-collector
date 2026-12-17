import detail_fixture
import document_fixture
"""R38–R41: metadata-first collection and independent archive acceptance."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pcm import cli, collector, database, parser
import list_audit_fixture as crawl
from pcm.verify import verify
from listing_fixture import listing_html
from test_core import ID, U, HTML
from test_review import FakeClient, rss

DOC = parser.BASE + '/pcm/download?seqNo=0000000001'
OTHER_DOC = parser.BASE + '/pcm/download?seqNo=0000000002'


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'db'
        self.db = database.connect(self.path)
        self.addCleanup(self.db.close)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def client(self):
        return FakeClient({parser.FEEDS['notice']: rss(U), parser.FEEDS['result']: rss(kind='result'),
                           U: HTML.encode(), DOC: b'%PDF-1.7 test'})

    def scan(self):
        for tab in crawl.TABS:
            html = listing_html([], tab)
            url = crawl.list_url(tab)
            with cli.run_record(self.db, SimpleNamespace(command='crawl', tab=tab, verify=False)):
                crawl.record_list(self.db, url, tab, 1, html, '', count=0, complete=True)
            with cli.run_record(self.db, SimpleNamespace(command='crawl', tab=tab, verify=True)):
                crawl.verify_page(self.db, tab, 1, '', url, html)
                crawl.mark_verified(self.db, tab)

    def metadata(self):
        self.scan()
        detail_fixture.retrieve_page(self.db, self.client(), ID, 'notice')

    def count(self, table):
        return self.db.execute('SELECT count(*) FROM ' + table).fetchone()[0]

    def test_default_sync_keeps_rss_without_downloading(self):
        client = self.client()
        collector.sync(self.db, client)
        self.assertEqual(client.calls, list(parser.FEEDS.values()))
        self.assertEqual(self.count('documents'), 0)
        self.assertEqual(self.count('document_assets'), 0)
        self.assertEqual(self.count('pending_pages'), 1)
        self.assertEqual(cli.case_view(self.db, ID)['cases'][0]['url'], U)
        self.assertTrue(verify(self.db)['passed'])

    def test_default_sync_does_not_retry_failed_document(self):
        detail_fixture.retrieve_page(self.db, self.client(), ID, 'notice', priority=True)
        with self.assertRaises(document_fixture.DocumentRejected):
            document_fixture.save_document(self.db, DOC, b'<html>error</html>', 'text/html')
        client = self.client()
        collector.sync(self.db, client)
        self.assertNotIn(DOC, client.calls)
        self.assertIsNotNone(self.db.execute('SELECT error FROM pending_documents').fetchone()[0])
        self.assertEqual(self.count('document_rejections'), 1)

    def test_metadata_complete_with_pending_documents(self):
        self.metadata()
        report = verify(self.db, complete=True)
        self.assertTrue(report['passed'])
        self.assertTrue(report['complete'])
        self.assertFalse(report['archive_complete'])
        self.assertEqual(report['coverage']['pending']['pending_documents'], {'total': 1, 'failed': 0})
        self.assertFalse(verify(self.db, complete_archive=True)['passed'])

    def test_metadata_complete_with_failed_optional_document(self):
        self.metadata()
        with self.assertRaises(document_fixture.DocumentRejected):
            document_fixture.save_document(self.db, DOC, b'<html>error</html>', 'text/html')
        report = verify(self.db, complete=True)
        self.assertTrue(report['passed'])
        self.assertTrue(report['complete'])
        self.assertFalse(report['archive_complete'])
        self.assertEqual(report['coverage']['pending']['pending_documents'], {'total': 1, 'failed': 1})
        self.assertFalse(verify(self.db, complete_archive=True)['passed'])
        self.assertEqual(self.count('document_rejections'), 1)

    def test_archive_complete_after_explicit_download(self):
        self.metadata()
        document_fixture.save_document(self.db, DOC, b'%PDF-1.7 test', 'application/pdf')
        report = verify(self.db, complete_archive=True)
        self.assertTrue(report['passed'])
        self.assertTrue(report['complete'])
        self.assertTrue(report['archive_complete'])
        self.assertEqual(self.count('document_assets'), 1)
        self.assertEqual(self.count('pending_documents'), 0)

    def test_missing_detail_or_verification_blocks_both_modes(self):
        self.metadata()
        document_fixture.save_document(self.db, DOC, b'%PDF-1.7 test', 'application/pdf')
        with self.db:
            database.enqueue_page(self.db, ID, 'notice', refresh=True)
        for opts in ({'complete': True}, {'complete_archive': True}):
            self.assertFalse(verify(self.db, **opts)['passed'])
        with self.db:
            self.db.execute('DELETE FROM pending_pages')
            self.db.execute("DELETE FROM crawl_verification WHERE tab='past'")
        for opts in ({'complete': True}, {'complete_archive': True}):
            self.assertFalse(verify(self.db, **opts)['passed'])

    def test_missing_document_link_job_is_integrity_failure(self):
        self.metadata()
        with self.db:
            self.db.execute('DELETE FROM pending_documents')
        for opts in ({}, {'complete': True}, {'complete_archive': True}):
            result = verify(self.db, **opts)
            self.assertFalse(result['passed'])
            self.assertFalse(result['integrity_ok'])
            self.assertFalse(result['complete'])
            self.assertFalse(result['archive_complete'])

    def test_historical_document_without_asset_or_job_is_not_complete(self):
        self.metadata()
        # A later page omits the document, but the discovered URL is still known.
        updated = HTML.replace('<a href="/pcm/download?seqNo=0000000001">案</a>', '')
        detail_fixture.retrieve_page(self.db, FakeClient({U: updated.encode()}), ID, 'notice')
        self.assertTrue(verify(self.db, complete=True)['passed'])
        self.assertFalse(verify(self.db, complete_archive=True)['passed'])
        with self.db:
            self.db.execute('DELETE FROM pending_documents')
        for opts in ({}, {'complete': True}, {'complete_archive': True}):
            report = verify(self.db, **opts)
            self.assertFalse(report['passed'])
            self.assertFalse(report['integrity_ok'])
            self.assertFalse(report['archive_complete'])

    def test_stored_document_corruption_blocks_both_modes(self):
        self.metadata()
        document_fixture.save_document(self.db, DOC, b'%PDF-1.7 test', 'application/pdf')
        with self.db:
            self.db.execute("UPDATE blobs SET body=x'00' WHERE sha256 IN (SELECT sha256 FROM document_revisions)")
        for opts in ({}, {'complete': True}, {'complete_archive': True}):
            report = verify(self.db, **opts)
            self.assertFalse(report['passed'])
            self.assertFalse(report['integrity_ok'])
            self.assertFalse(report['complete'])
            self.assertFalse(report['archive_complete'])

    def test_cli_modes_and_read_only(self):
        self.metadata()
        before = self.db.serialize()
        for flag, code in [('--complete', 0), ('--complete-archive', 1)]:
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.main(['verify', flag, '--db', str(self.path)]), code)
            self.assertEqual(json.loads(out.getvalue())['passed'], code == 0)
        self.assertEqual(self.db.serialize(), before)
        with self.assertRaises(SystemExit) as err:
            cli.main(['verify', '--complete', '--complete-archive', '--db', str(self.path)])
        self.assertEqual(err.exception.code, 2)


    def test_version(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as err:
            cli.main(['--version'])
        self.assertEqual(err.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), '0.1.0')
