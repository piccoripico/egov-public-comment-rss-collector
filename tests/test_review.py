"""Regression tests from v0.1 review; all HTTP responses are synthetic."""
import io
import json
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch

from pcm.parser import BASE, FEEDS, case_ref, case_url, parse_detail
from pcm.client import Client
from pcm.database import connect
from pcm.collector import sync
from pcm.cli import main
from test_core import ID, U, R, HTML, RESULT

ARCHIVE = U + '&bMode=1&bScreen=Pcm1040'
OTHER = '123456789'
ERROR = '<h1>ご迷惑をお掛けします</h1><p>システムエラーが発生しました。</p>'


def rss(*urls, kind=None):
    from rss_fixture import feed
    return feed(*urls,kind=kind)


class FakeClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_document(self,url):
        body,media=self.get(url)
        return body,media,None

    def get(self, url, limit=None):
        self.calls.append(url)
        value = self.responses[url]
        if isinstance(value, Exception):
            raise value
        return value, 'application/pdf' if '/download' in url else 'text/html'


class Review(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = connect(Path(self.tmp.name) / 'db')
        self.addCleanup(self.db.close)
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def client(self):
        return FakeClient({R: RESULT.encode(), U: ERROR.encode(), ARCHIVE: HTML.replace('募集中', '受付締切').encode(), BASE+'/pcm/download?seqNo=0000000001': b'%PDF-1.7 test'})


    def test_error_reports_context_and_does_not_save(self):
        with self.assertRaisesRegex(ValueError, 'システムエラー.*'+ID):
            parse_detail(ERROR, U, ID, 'notice')
        with self.assertRaisesRegex(ValueError, 'expected.*'+ID+'.*actual.*'+OTHER):
            parse_detail(HTML.replace(ID, OTHER), U, ID, 'notice')
        self.assertEqual(self.db.execute('select count(*) from pages').fetchone()[0], 0)

    def test_wrong_link_identity(self):
        with self.assertRaisesRegex(ValueError, 'Related notice'):
            parse_detail(RESULT.replace(U.replace('&','&amp;'), case_url(OTHER,'notice').replace('&','&amp;')), R, ID, 'result')

    def test_invalid_reference(self):
        self.assertIsNone(case_ref(U.replace('/pcm/detail','/unrelated')))
        self.assertIsNone(case_ref(U+'&id='+OTHER))
        self.assertIsNone(case_ref(U.replace('Mode=0','Mode=0&mode=1')))
        self.assertIsNone(case_ref(U.replace('e-gov.go.jp','e-gov.go.jp:bad')))

    def test_invalid_delay(self):
        for value in (float('nan'), float('inf'), 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Client(value)

    def test_sync_does_not_follow_related_notice(self):
        client = self.client()
        client.responses.update({FEEDS['notice']:rss(U), FEEDS['result']:rss(R)})
        sync(self.db,client)
        self.assertEqual(client.calls,list(FEEDS.values()))
        self.assertEqual(self.db.execute('SELECT count(*) FROM pending_pages').fetchone()[0],2)

    def test_sync_preserves_failed_detail_queue(self):
        client = self.client()
        client.responses.update({FEEDS['notice']:rss(U), FEEDS['result']:rss(R)})
        sync(self.db,client)
        with self.db:
            self.db.execute("UPDATE pending_pages SET error='synthetic detail error'")
        client.responses.update({FEEDS['notice']:rss(), FEEDS['result']:rss(kind='result')})
        client.calls.clear()
        sync(self.db,client)
        self.assertEqual(client.calls,list(FEEDS.values()))
        self.assertEqual(self.db.execute('SELECT count(error) FROM pending_pages').fetchone()[0],2)

    def test_feed_discovery_survives_second_feed_failure(self):
        from urllib.error import URLError
        client = self.client()
        client.responses.update({FEEDS['notice']:rss(U), FEEDS['result']:URLError('offline')})
        with self.assertRaises(URLError):
            sync(self.db, client)
        self.assertEqual(tuple(self.db.execute('select case_id,kind from pending_pages').fetchone()), (ID, 'notice'))

    def test_rate_limit_stops_and_preserves_queue(self):
        from urllib.error import HTTPError
        client = self.client()
        client.responses.update({FEEDS['notice']:rss(U), FEEDS['result']:HTTPError(FEEDS['result'],429,'Too Many Requests',{},None)})
        with self.assertRaises(HTTPError):
            sync(self.db,client)
        self.assertEqual(client.calls,list(FEEDS.values()))
        self.assertEqual(self.db.execute('SELECT count(*) FROM pending_pages').fetchone()[0],1)

    def test_pending_command(self):
        with self.db:
            self.db.execute('INSERT INTO pending_pages(case_id,kind,priority,refresh,error) VALUES(?,?,1,1,?)',(ID,'notice','test error'))
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['pending','--all','--db',str(Path(self.tmp.name)/'db')]),0)
        self.assertEqual(json.loads(output.getvalue())['pending_pages'], [{'case_id':ID,'kind':'notice','priority':1,'refresh':1,'error':'test error'}])
