import detail_fixture
import document_fixture
import json
import unittest
from pathlib import Path
from pcm import parser


class V010(unittest.TestCase):
    def test_txt_rejects_error_and_missing_evidence(self):
        url=parser.BASE+'/pcm/download?seqNo=0000000001'
        for body,media,declared,name in [(b'<html>error</html>','text/plain',{'TXT'},'a.txt'),(b'{"error":1}','text/plain',{'TXT'},'a.txt'),(b'a\0b','text/plain',{'TXT'},'a.txt'),(b'abc','text/plain',set(),'a.txt'),(b'abc','text/plain',{'TXT'},None),(b'abc','text/html',{'TXT'},'a.txt'),(b'abc','text/plain',{'TXT'},'a.pdf')]:
            with self.subTest(body=body,media=media,declared=declared,name=name):
                with self.assertRaises(ValueError): parser.detect_document(body,media,url,declared,name)
        self.assertEqual(parser.detect_document('意見'.encode(), 'text/plain',url,{'TXT'},'a.txt'),'txt')
    def test_unknown_official_link(self):
        from test_core import HTML,U,ID
        with self.assertRaises(ValueError): parser.parse_detail(HTML.replace('/pcm/download?seqNo=0000000001','/pcm/unknown'),U,ID,'notice')


    def test_txt_store_verify(self):
        import tempfile
        from contextlib import closing
        from pcm import database,collector
        from pcm.verify import verify
        from test_review import FakeClient
        from test_core import ID,U,HTML
        url=parser.BASE+'/pcm/download?seqNo=0000000001'
        html=HTML.replace('>案</a>','>案</a><span class="egovui-badge">TXT</span>')
        # Badge must be scoped to the file link, not to the adjacent external reference.
        html=html.replace('<a href="/pcm/download?seqNo=0000000001">案</a><span class="egovui-badge">TXT</span>','<span><a href="/pcm/download?seqNo=0000000001">案</a><span class="egovui-badge">TXT</span></span>')
        with tempfile.TemporaryDirectory() as td, closing(database.connect(Path(td)/'db')) as db:
            detail_fixture.retrieve_page(db,FakeClient({U:html.encode()}),ID,'notice')
            self.assertTrue(document_fixture.save_document(db,url,'日本語'.encode('cp932'),'text/plain','a.txt'))
            self.assertTrue(verify(db)['passed'])
            with self.assertRaises(ValueError): document_fixture.save_document(db,parser.BASE+'/servlet/Public',b'%PDF-1.7','application/pdf')

    def test_synthetic_txt_cp932(self):
        url=parser.BASE+'/pcm/download?seqNo=0000000001'
        for text in ('架空の意見募集結果\r\n意見と回答\r\n','仮の結果概要\r\n','架空の別紙\r\n例示の文章\r\n'):
            body=text.encode('cp932')
            with self.assertRaises(UnicodeDecodeError):
                body.decode('utf-8')
            self.assertEqual(parser.detect_document(body,'text/plain',url,{'TXT'},'sample.txt'),'txt')

    def test_synthetic_navigation(self):
        from test_core import ID,R,RESULT
        html=RESULT.replace('</table>', '') + f'''<tr><th>その他</th><td><a href="{parser.BASE}/servlet/Public" onclick="checkClick('file_2',2);">公募時の画面</a></td></tr></table>'''
        data=parser.parse_detail(html,R,ID,'result')
        self.assertTrue(data['related_notice'])
        self.assertNotIn(parser.BASE+'/servlet/Public',[d['url'] for d in data['documents']])
        self.assertTrue(any(r['url']==parser.BASE+'/servlet/Public' and r['role']=='navigation' for r in data['references']))
