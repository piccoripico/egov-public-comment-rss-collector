"""Public release boundaries. All responses are invented locally."""
import io
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from pcm import cli, collector, database, parser
from pcm.client import Client
from test_core import ID, U, R, HTML, RESULT
from test_review import FakeClient, rss, ARCHIVE


class PublicScope(unittest.TestCase):
    def test_excluded_commands(self):
        for args in (['crawl'], ['details'], ['documents'], ['fetch', ID, 'notice'], ['recheck'], ['sync', '--documents']):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                cli.main(args)
            self.assertEqual(e.exception.code, 2)

    def test_client_does_not_fetch_lists_or_bodies(self):
        client = Client()
        for url in (U,R,ARCHIVE,parser.BASE + '/pcm/list', parser.BASE + '/pcm/download?seqNo=0000000001'):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, 'scope'):
                with patch.object(client.opener, "open", side_effect=AssertionError("network not allowed in tests")):
                    client.get(url)

    def test_imported_unrelated_jobs_not_processed(self):
        other = '999999998'
        other_url = parser.case_url(other, 'notice')
        with tempfile.TemporaryDirectory() as td, closing(database.connect(Path(td)/'db')) as db:
            database.save_page(db, parser.parse_detail(HTML.replace(ID, other), other_url, other, 'notice'))
            with db:
                db.execute("UPDATE pages SET checked_at='2000-01-01T00:00:00+00:00'")
                database.enqueue_page(db, other, 'notice', priority=True, refresh=True)
            client = FakeClient({parser.FEEDS['notice']:rss(U), parser.FEEDS['result']:rss(kind='result'), U:HTML.encode(), other_url:HTML.replace(ID,other).encode()})
            collector.sync(db, client)
            self.assertEqual(client.calls, list(parser.FEEDS.values()))
            self.assertIsNotNone(db.execute('SELECT 1 FROM pending_pages WHERE case_id=?',(other,)).fetchone())

    def test_result_does_not_fetch_related_notice(self):
        with tempfile.TemporaryDirectory() as td, closing(database.connect(Path(td)/'db')) as db:
            client=FakeClient({parser.FEEDS['notice']:rss(),parser.FEEDS['result']:rss(R)})
            collector.sync(db,client)
            self.assertEqual(client.calls,list(parser.FEEDS.values()))
            self.assertIsNone(database.current_page(db,ID,'notice'))
            self.assertIsNone(database.current_page(db,ID,'result'))
            self.assertEqual(db.execute('SELECT kind FROM cases').fetchone()[0],'result')

    def test_rss_notice_and_result_are_independent_observations(self):
        with tempfile.TemporaryDirectory() as td, closing(database.connect(Path(td)/'db')) as db:
            client=FakeClient({parser.FEEDS['notice']:rss(U),parser.FEEDS['result']:rss(kind='result')})
            collector.sync(db,client)
            client.responses.update({parser.FEEDS['notice']:rss(),parser.FEEDS['result']:rss(R)})
            client.calls.clear()
            collector.sync(db,client)
            self.assertEqual(client.calls,list(parser.FEEDS.values()))
            self.assertEqual([r[0] for r in db.execute('SELECT kind FROM cases ORDER BY kind')],['notice','result'])
            self.assertEqual(db.execute('SELECT count(*) FROM pages').fetchone()[0],0)
            from pcm.verify import verify
            self.assertTrue(verify(db)['passed'])

    def test_redirect_scope_and_rate(self):
        from unittest.mock import Mock
        from urllib.request import Request
        from pcm.client import OfficialRedirect
        wait=Mock()
        handler=OfficialRedirect(wait)
        feed=parser.FEEDS['notice']
        for target in (U,R,ARCHIVE,parser.FEEDS['result'],parser.BASE+'/pcm/list','https://example.org/'):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError,'scope'):
                handler.redirect_request(Request(feed),None,302,'Found',{},target)
        wait.assert_not_called()
        self.assertEqual(handler.redirect_request(Request(feed),None,302,'Found',{},feed).full_url,feed)
        wait.assert_called_once_with()

