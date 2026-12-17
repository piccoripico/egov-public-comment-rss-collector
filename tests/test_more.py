import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from pcm.parser import case_url, case_ref, feed_cases, parse_detail
from pcm.database import connect, save_page
from document_fixture import save_document
from pcm.cli import main, export_case
from test_core import HTML, ID, U

class More(unittest.TestCase):
    def test_rdf(self):
        url='https://public-comment.e-gov.go.jp/servlet/Public?CLASSNAME=PCM1040&amp;Mode=1&amp;id=999999991'
        from rss_fixture import feed
        self.assertEqual(feed_cases(feed(url.replace('&amp;','&')),'result'),[(ID,'result')])
        with self.assertRaises(ValueError): feed_cases(b'<rss><channel><item><link>https://example.com</link></item></channel></rss>','result')
        self.assertIsNone(case_ref('https://example.com/?CLASSNAME=PCM1040&Mode=1&id='+ID))
    def test_export(self):
        with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/'db')) as db:
            data=parse_detail(HTML,U,ID,'notice')
            save_page(db,data)
            save_document(db,data['documents'][0]['url'],b'%PDF-1.7 test','application/pdf')
            export_case(db,ID,Path(tmp)/'out')
            files=list((Path(tmp)/'out'/ID/'notice').glob('*.pdf'))
            self.assertEqual(len(files),1)
            self.assertEqual(files[0].read_bytes(),b'%PDF-1.7 test')
            with self.assertRaises(FileExistsError): export_case(db,ID,Path(tmp)/'out')
    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(main(['list','--db',str(Path(tmp)/'db')]),0)
