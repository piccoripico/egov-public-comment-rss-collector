import document_fixture
from contextlib import closing
import io, json, tempfile, unittest, zipfile
from pathlib import Path
from pcm import parser, database, collector
from test_core import HTML, RESULT, ID, U, R

class V07(unittest.TestCase):
    def test_status_scope(self):
        x=RESULT.replace('</table>','<tr><th>資料</th><td><a href="/pcm/download?seqNo=0000000001">結果公示</a></td></tr></table>')
        self.assertIsNone(parser.parse_detail(x,R,ID,'result')['status'])
    def test_declared_format_and_lines(self):
        x=HTML.replace('>案</a>','>案</a><span class="egovui-badge">Word</span>').replace('</table>','<tr><th>カテゴリー</th><td>農業<br>環境</td></tr><tr><th>備考</th><td>甲<br>乙</td></tr></table>')
        data=parser.parse_detail(x,U,ID,'notice')
        self.assertEqual(data['documents'][0]['declared_format'],'Word')
        self.assertEqual(data['fields']['カテゴリー'],['農業','環境'])
        self.assertEqual(data['fields']['備考'],'甲\n乙')
    def test_word_generic_mime(self):
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            z.writestr('[Content_Types].xml','<Types/>'); z.writestr('word/document.xml','<document/>')
        self.assertEqual(parser.detect_document(out.getvalue(),'application/octetstream','url',{'Word'}),'docx')
        with self.assertRaises(ValueError): parser.detect_document(b'%PDF-1.7','application/octetstream','url',{'Word'})
    def test_rejected_body_preserved(self):
        with tempfile.TemporaryDirectory() as tmp, closing(database.connect(Path(tmp)/'db')) as db:
            url=parser.BASE+'/pcm/download?seqNo=0000000001'
            database.save_page(db,parser.parse_detail(HTML,U,ID,'notice'))
            with self.assertRaises(ValueError): document_fixture.save_document(db,url,b'bad','text/plain')
            self.assertEqual(db.execute('SELECT body FROM document_rejections JOIN blobs USING(sha256)').fetchone()[0],b'bad')
            self.assertEqual(db.execute('SELECT count(*) FROM pending_documents').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM document_assets').fetchone()[0],0)
    def test_rss_metadata(self):
        x='<item><title>題名</title><description>カテゴリー：農業&lt;br/&gt;問合せ先：甲</description></item>'
        data=parser.rss_metadata(x)
        self.assertEqual(data['title'],'題名'); self.assertEqual(data['fields']['カテゴリー'],['農業'])
    def test_list_metadata(self):
        from listing_fixture import listing_html
        data=parser.list_metadata(listing_html([ID],'notice'),'notice')[0]
        self.assertEqual(data['fields']['所管省庁'],'省庁'); self.assertEqual(data['fields']['カテゴリー'],['農業'])
    def test_stale_active_outside_rss_is_not_fetched(self):
        from test_review import FakeClient, rss
        with tempfile.TemporaryDirectory() as tmp, closing(database.connect(Path(tmp)/'db')) as db:
            database.record_feed(db,parser.FEEDS['notice'],rss(U),'notice')
            database.save_page(db,parser.parse_detail(HTML,U,ID,'notice'))
            with db: db.execute("UPDATE pages SET checked_at='2000-01-01T00:00:00+00:00'")
            client=FakeClient({parser.FEEDS['notice']:rss(),parser.FEEDS['result']:rss(kind='result')})
            collector.sync(db,client)
            self.assertEqual(client.calls,list(parser.FEEDS.values()))
            self.assertEqual(db.execute('SELECT count(*) FROM pending_pages').fetchone()[0],0)

    def test_rejection_history_after_retry(self):
        with tempfile.TemporaryDirectory() as tmp, closing(database.connect(Path(tmp)/'db')) as db:
            url=parser.BASE+'/pcm/download?seqNo=0000000001'
            database.save_page(db,parser.parse_detail(HTML,U,ID,'notice'))
            with self.assertRaises(ValueError): document_fixture.save_document(db,url,b'error','application/octetstream','error.bin')
            self.assertIsNotNone(db.execute('SELECT error FROM pending_documents').fetchone()[0])
            document_fixture.save_document(db,url,b'%PDF-1.7','application/octetstream','actual.pdf')
            self.assertEqual(db.execute('SELECT detected_format,filename,size FROM document_revisions').fetchone()[:],('pdf','actual.pdf',8))
            self.assertEqual(db.execute('SELECT count(*) FROM document_rejections').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM pending_documents').fetchone()[0],0)
    def test_missing_list_field_rejected(self):
        from listing_fixture import listing_html
        html=listing_html([ID],'notice').replace('所管省庁','未知の項目')
        with self.assertRaisesRegex(ValueError,'Missing listing metadata'):
            parser.list_metadata(html,'notice')
    def test_source_indentation_not_line_break(self):
        from bs4 import BeautifulSoup
        node=BeautifulSoup('<td><span>甲</span>\n<span>乙</span><!-- hidden --><br>丙</td>','html.parser').td
        self.assertEqual(parser.field_text(node),'甲 乙\n丙')
