import unittest, tempfile
from contextlib import closing
from pathlib import Path
from pcm.parser import case_url, feed_cases, parse_detail, list_ids
from pcm.database import connect, save_page
from document_fixture import save_document

ID='999999991'
U=case_url(ID,'notice')
R=case_url(ID,'result')
HTML=f'''<html><h1>案件の題名</h1><span class="egovui-detail-comment-status">募集中</span><table><tr><th>案件番号</th><td>{ID}</td></tr><tr><th>根拠法令条項</th><td>法律第1条</td></tr><tr><th>命令などの案</th><td><a href="/pcm/download?seqNo=0000000001">案</a><a href="https://example.org/a.pdf">外部</a></td></tr></table></html>'''
RESULT=f'''<h1>結果</h1><table><tr><th>案件番号</th><td>{ID}</td></tr><tr><th>結果の公示日</th><td>2026年9月30日</td></tr><tr><th>公募時の内容</th><td><a href="{U.replace('&','&amp;')}">公募時の画面</a></td></tr></table>'''
class Tests(unittest.TestCase):
 def test_feed(self):
  from rss_fixture import feed
  self.assertEqual(feed_cases(feed(U),'notice'),[(ID,'notice')])
 def test_parse(self):
  x=parse_detail(HTML,U,ID,'notice'); self.assertEqual(x['fields']['根拠法令条項'],'法律第1条'); self.assertEqual(len(x['documents']),1); self.assertEqual(x['references'][0]['role'],'external'); self.assertEqual(x['status'],'募集中')
  self.assertEqual(parse_detail(RESULT,R,ID,'result')['related_notice'],True)
  with self.assertRaises(ValueError): parse_detail(HTML,U,'999999999','notice')
 def test_list(self):
  self.assertEqual(list_ids('案件番号 999999991\n案件番号999999991\n案件番号 123456789'),[ID,'123456789'])
 def test_db(self):
  with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/'db')) as db:
   data=parse_detail(HTML,U,ID,'notice')
   url=data['documents'][0]['url']
   self.assertTrue(save_page(db,data)); self.assertFalse(save_page(db,data))
   self.assertTrue(save_document(db,url,b'%PDF-1.7 abc','application/pdf'))
   self.assertFalse(save_document(db,url,b'%PDF-1.7 abc','application/pdf'))
   self.assertTrue(save_document(db,url,b'%PDF-1.7 def','application/pdf'))
   self.assertTrue(save_page(db,parse_detail(RESULT,R,ID,'result')))
   self.assertEqual(db.execute('select count(*) from pages').fetchone()[0],2)
   self.assertEqual(db.execute('select count(*) from revisions').fetchone()[0],2)
   self.assertEqual(db.execute('select count(*) from document_revisions').fetchone()[0],2)
   self.assertEqual(db.execute('select count(*) from blobs').fetchone()[0],2)
 def test_html_attachment(self):
  with tempfile.TemporaryDirectory() as tmp, closing(connect(Path(tmp)/'db')) as db:
   data=parse_detail(HTML,U,ID,'notice')
   save_page(db,data)
   with self.assertRaises(ValueError): save_document(db,data['documents'][0]['url'],b'<html>error</html>','text/html')
   self.assertEqual(db.execute('select count(*) from pages').fetchone()[0],1)
   self.assertEqual(db.execute('select count(*) from document_assets').fetchone()[0],0)
if __name__=='__main__': unittest.main()
