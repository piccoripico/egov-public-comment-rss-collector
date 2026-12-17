from pcm.parser import case_url
from html import escape

def listing_html(ids,tab):
    kind='notice' if tab=='notice' else 'result'
    labels = ['案の公示日','受付締切日時'] if tab=='notice' else ['結果の公示日','提出意見数'] + (['案の公示日'] if tab=='past' else [])
    fields = ''.join(f'<div class="egovui-comment-detail"><span>{label}</span><span>値</span></div>' for label in labels)
    return '<html>'+''.join(f'''<div class="egovui-link-area-cursor" onclick="document.forms['formDetail'].action='{escape(case_url(i,kind,past=tab=='past'),quote=True)}';"><div class="egovui-list-tags"><span class="egovui-badge">農業</span></div><h2>案件</h2><div class="egovui-comment-detail"><span>案件番号</span><span>{i}</span></div><div class="egovui-comment-detail"><span>所管省庁</span><span>省庁</span></div>{fields}</div>''' for i in ids)+'</html>'
