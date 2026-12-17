import detail_fixture
import unittest, tempfile, io, json
from contextlib import redirect_stdout, closing
from pathlib import Path
from pcm import parser, database, collector, cli
import list_audit_fixture as crawl
from test_core import HTML, ID, U, R, RESULT
from test_review import FakeClient, rss
from listing_fixture import listing_html

class V08(unittest.TestCase):
    def test_new_does_not_change_revision(self):
        x=HTML.replace('</table>','<tr><th>案の公示日</th><td>2026年12月14日<strong class="egovui-new">NEW</strong></td></tr></table>')
        a=parser.parse_detail(x,U,ID,'notice'); b=parser.parse_detail(x.replace('<strong class="egovui-new">NEW</strong>',''),U,ID,'notice')
        self.assertEqual(a,b)
        self.assertEqual(a['fields']['案の公示日'],'2026年12月14日')
        self.assertTrue(parser.detail_metadata(x)['new'])
    def test_types(self):
        self.assertEqual(parser.typed_fields({'案の公示日':'2026/12/14','受付締切日時':'2026年12月29日0時0分','提出意見数':'－'}),{'案の公示日':'2026-12-14','受付締切日時':'2026-12-29T00:00:00+09:00','提出意見数':None})
        self.assertEqual(parser.typed_fields({'提出意見数':'0'})['提出意見数'],0)
        self.assertEqual(parser.typed_fields({'案の公示日':'2026/02/30'})['案の公示日'],None)
    def test_js_identity(self):
        link=f'<a href="javascript:void(0)" onclick="send(\'sendDetails\',\'{ID}\')">公募時の画面</a>'
        x=RESULT[:RESULT.index('<a href=')]+link+'</td></tr></table>'
        self.assertTrue(parser.parse_detail(x,R,ID,'result')['related_notice'])
        with self.assertRaises(ValueError): parser.parse_detail(x.replace("sendDetails','"+ID,"sendDetails','999999999"),R,ID,'result')
        with self.assertRaises(ValueError): parser.parse_detail(x.replace(link,'公募時の画面'),R,ID,'result')
    def test_list_semantic_comparison(self):
        x=listing_html([ID],'past'); y=x.replace('案件</h2>','案件<strong class="egovui-new">NEW</strong></h2>')
        self.assertEqual(crawl.list_fingerprint(parser.list_metadata(x,'past')),crawl.list_fingerprint(parser.list_metadata(y,'past')))
        self.assertNotEqual(crawl.list_fingerprint(parser.list_metadata(x,'past')),crawl.list_fingerprint(parser.list_metadata(x.replace('農業','環境'),'past')))
    def test_show_list_only(self):
        with tempfile.TemporaryDirectory() as tmp, closing(database.connect(Path(tmp)/'db')) as db:
            crawl.record_list(db,crawl.list_url('past'),'past',1,listing_html([ID],'past'),f'案件番号 {ID}')
            data=cli.case_view(db,ID)
            self.assertEqual(data['id'],ID); self.assertEqual(data['cases'],[]); self.assertEqual(len(data['observations']),1)
    def test_sync_summary(self):
        with tempfile.TemporaryDirectory() as tmp, closing(database.connect(Path(tmp)/'db')) as db, redirect_stdout(io.StringIO()) as out:
            collector.sync(db,FakeClient({parser.FEEDS['notice']:rss(),parser.FEEDS['result']:rss(kind='result')}))
            self.assertIn('RSS: 2 feeds, 0 items',out.getvalue()); self.assertIn('Sync completed successfully.',out.getvalue())

    def test_http_and_js_both_validated(self):
        from html import escape
        link=f'''<a href="{escape(U)}" onclick="send('sendDetails','{ID}')">公募時の画面</a>'''
        x=RESULT[:RESULT.index('<a href=')]+link+'</td></tr></table>'
        self.assertTrue(parser.parse_detail(x,R,ID,'result')['related_notice'])
        with self.assertRaises(ValueError): parser.parse_detail(x.replace("sendDetails','"+ID,"sendDetails','999999999"),R,ID,'result')
        with self.assertRaises(ValueError): parser.parse_detail(x.replace(escape(U),escape(parser.case_url('999999999','notice'))),R,ID,'result')
    def test_counts_and_missing_dates(self):
        for raw,expected in [('1,234',1234),('1,2',None),('－',None),('0',0),('-1',None)]:
            self.assertEqual(parser.typed_fields({'提出意見数':raw})['提出意見数'],expected)
        self.assertEqual(parser.typed_fields({'受付締切日時':'2027/01/19 23:59'})['受付締切日時'],'2027-01-19T23:59:00+09:00')
    def test_new_observations_same_revision(self):
        x=HTML.replace('</table>','<tr><th>案の公示日</th><td>2026年12月14日<strong class="egovui-new">NEW</strong></td></tr></table>')
        with tempfile.TemporaryDirectory() as tmp, closing(database.connect(Path(tmp)/'db')) as db:
            detail_fixture.retrieve_page(db,FakeClient({U:x.encode()}),ID,'notice')
            detail_fixture.retrieve_page(db,FakeClient({U:x.replace('<strong class="egovui-new">NEW</strong>','').encode()}),ID,'notice')
            self.assertEqual(db.execute('SELECT count(*) FROM revisions').fetchone()[0],1)
            obs=cli.case_view(db,ID)['observations']
            self.assertEqual({v['metadata']['new'] for v in obs},{True,False})
