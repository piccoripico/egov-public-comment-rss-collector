"""Synthetic RSS 1.0 documents; no captured content."""
from xml.sax.saxutils import escape, quoteattr
from pcm.parser import FEEDS, case_ref


def feed(*urls, kind=None, title='試験案件', description='', extra=''):
    kind = kind or (case_ref(urls[0])[1] if urls and case_ref(urls[0]) else 'notice')
    seq = ''.join('<rdf:li rdf:resource='+quoteattr(url)+'/>' for url in urls)
    items = ''.join('<item rdf:about='+quoteattr(url)+'><title>'+escape(title)+'</title><link>'+escape(url)+'</link><description>'+escape(description)+'</description><dc:date>2026-01-01T00:00:00Z</dc:date>'+extra+'</item>' for url in urls)
    return ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<channel rdf:about='+quoteattr(FEEDS[kind])+'><title>試験</title><description>試験</description><link>https://public-comment.e-gov.go.jp/</link><items><rdf:Seq>'+seq+'</rdf:Seq></items></channel>'+items+'</rdf:RDF>').encode()
