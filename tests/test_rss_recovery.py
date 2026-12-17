"""Regression tests for rejected RSS evidence and recovery."""
import csv
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from xml.etree.ElementTree import ParseError
from pcm import cli, database, parser, csv_export
from pcm.verify import verify
from rss_fixture import feed
from test_core import U, R


class RssRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'db.sqlite3'
        self.db = self.enterContext(closing(database.connect(self.path)))

    def record(self, raw, kind='notice'):
        return database.record_feed(self.db, parser.FEEDS[kind], raw, kind)

    def reject(self, raw=b'<rss/>', kind='notice'):
        with self.assertRaises((ValueError, ParseError)):
            self.record(raw, kind)

    def test_recovery_retains_raw_and_no_case_updates(self):
        self.record(feed(U))
        before = list(map(tuple, self.db.execute('SELECT * FROM rss_items')))
        self.reject()
        self.assertFalse(verify(self.db)['passed'])
        self.assertEqual(list(map(tuple, self.db.execute('SELECT * FROM rss_items'))), before)
        self.assertEqual(self.db.execute('SELECT count(*) FROM cases').fetchone()[0], 1)
        self.record(feed(R), 'result')
        self.assertFalse(verify(self.db)['passed'])
        self.record(feed(U))
        report = verify(self.db)
        self.assertTrue(report['passed'], report['errors'])
        self.assertEqual(report['counts']['rss_rejections'], 1)
        row = self.db.execute("SELECT source_id,body FROM sources JOIN blobs USING(sha256) WHERE category='rss_rejection'").fetchone()
        self.assertEqual(row['body'], b'<rss/>')
        self.assertIsNone(self.db.execute('SELECT 1 FROM source_refs WHERE source_id=?', (row['source_id'],)).fetchone())
        self.assertEqual(self.db.execute('SELECT count(*) FROM cases').fetchone()[0], 2)

    def test_empty_valid_feed_recovers_and_repeated_rejection_reopens(self):
        self.reject(b'<broken')
        self.record(feed(kind='notice'))
        self.assertTrue(verify(self.db)['passed'])
        self.reject(b'<broken')
        self.assertFalse(verify(self.db)['passed'])
        self.record(feed(kind='notice'))
        self.assertTrue(verify(self.db)['passed'])
        self.assertEqual(self.db.execute("SELECT count(*) FROM sources WHERE category='rss_rejection'").fetchone()[0], 1)

    def test_rejected_evidence_cannot_hide_valid_or_corrupt_data(self):
        self.record(feed(U))
        with self.db:
            self.db.execute("UPDATE sources SET category='rss_rejection'")
        self.assertFalse(verify(self.db)['passed'])
        # A well-formed zero-item feed cannot be disguised as a rejected response.
        self.record(feed(kind='notice'))
        with self.db:
            self.db.execute("UPDATE sources SET category='rss_rejection' WHERE source_id=(SELECT max(source_id) FROM sources)")
        self.record(feed(U,title='updated'))
        report = verify(self.db)
        self.assertFalse(report['passed'])
        self.assertTrue(any('valid' in e.lower() and 'reject' in e.lower() for e in report['errors']), report['errors'])

    def test_corrupt_rejected_blob_and_references_detected(self):
        self.reject()
        self.record(feed(U))
        self.assertIsNotNone(self.db.execute("SELECT source_id FROM sources WHERE category='rss_rejection'").fetchone())
        with self.db:
            self.db.execute("INSERT INTO source_refs SELECT (SELECT source_id FROM sources WHERE category='rss_rejection'),position,case_id,kind,item_xml,metadata FROM source_refs")
            self.db.execute("UPDATE blobs SET body=x'00' WHERE sha256 IN (SELECT sha256 FROM sources WHERE category='rss_rejection')")
        report = verify(self.db)
        self.assertFalse(report['passed'])
        self.assertTrue(any('Blob hash mismatch' in e for e in report['errors']))
        self.assertTrue(any('reject' in e.lower() and 'reference' in e.lower() for e in report['errors']))

    def test_invalid_accepted_source_is_not_ignored(self):
        self.reject()
        self.record(feed(U))
        with self.db:
            self.db.execute("UPDATE sources SET category='rss' WHERE category='rss_rejection'")
        self.assertFalse(verify(self.db)['passed'])

    def test_export_rejected_original_as_binary(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        self.reject(b'<html>error</html>')
        sid = self.db.execute('SELECT source_id FROM sources').fetchone()[0]
        with redirect_stdout(StringIO()):
            cli.export_source(self.db, sid, self.root / 'export')
        root = self.root / 'export' / f'source-{sid}'
        self.assertEqual((root / 'original.bin').read_bytes(), b'<html>error</html>')
        self.assertEqual(json.loads((root / 'metadata.json').read_text(encoding='utf-8'))['category'], 'rss_rejection')

    def test_reparse_after_recovery_preserves_rejected_source(self):
        import subprocess, sys
        from hashlib import sha256
        self.reject()
        self.record(feed(U))
        self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        before = sha256(self.path.read_bytes()).digest()
        output = self.root / 'new.sqlite3'
        script = Path(__file__).resolve().parents[1] / 'scripts/reparse_rss.py'
        result = subprocess.run([sys.executable, str(script), str(self.path), str(output)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sha256(self.path.read_bytes()).digest(), before)
        with closing(database.connect(output, readonly=True)) as db:
            self.assertTrue(verify(db)['passed'])
            self.assertEqual(db.execute("SELECT body FROM sources JOIN blobs USING(sha256) WHERE category='rss_rejection'").fetchone()[0], b'<rss/>')

    def test_cli_failed_then_successful_sync(self):
        from unittest.mock import patch
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from test_review import FakeClient
        # The private build uses RSSClient; the public build uses Client.
        name = 'RSSClient' if hasattr(cli, 'RSSClient') else 'Client'
        client = FakeClient({parser.FEEDS['notice']: b'<rss/>', parser.FEEDS['result']: feed(kind='result')})
        with patch.object(cli, name, return_value=client), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertNotEqual(cli.main(['sync', '--db', str(self.path)]), 0)
            self.assertNotEqual(cli.main(['verify', '--db', str(self.path)]), 0)
            client.responses[parser.FEEDS['notice']] = feed(U)
            self.assertEqual(cli.main(['sync', '--db', str(self.path)]), 0)
            self.assertEqual(cli.main(['verify', '--db', str(self.path)]), 0)
        self.assertEqual([row[0] for row in self.db.execute("SELECT state FROM runs WHERE command='sync' ORDER BY run_id")], ['failed','success'])
        self.assertEqual(self.db.execute("SELECT count(*) FROM run_events WHERE stage='rss' AND outcome='rejected'").fetchone()[0], 1)

    def test_csv_preserves_formula_like_text(self):
        self.record(feed(U, title='=1+1', description='問合せ先（所管省庁・部局名等）：+123'))
        csv_export.export_csv(self.db, self.root / 'csv')
        for name in ('cases.csv', 'rss.csv'):
            with (self.root / 'csv' / name).open(encoding='utf-8-sig', newline='') as file:
                row = next(csv.DictReader(file))
                self.assertEqual(row['案件名'], '=1+1')
                self.assertEqual(row['問合せ先（所管省庁・部局名等）'], '+123')
