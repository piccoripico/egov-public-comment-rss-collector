"""Parser for the e-Gov collector."""
import re
import io
import json
import unicodedata
import zipfile
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup, NavigableString, CData, Tag


BASE = 'https://public-comment.e-gov.go.jp'


HOST = urlsplit(BASE).hostname


FEEDS = {'notice': BASE+'/rss/pcm_list.xml', 'result': BASE+'/rss/pcm_result.xml'}


KINDS = {'notice': ('/pcm/detail', 'PCMMSTDETAIL', '0'), 'result': ('/pcm/1040', 'PCM1040', '1')}


ID_PATTERN = re.compile(r'[0-9]{9}')


def official(url):
    try:
        p = urlsplit(url)
        return (p.scheme == 'https' and p.hostname == HOST and
                p.port in (None, 443) and p.username is None and p.password is None)
    except ValueError:
        return False


def download_url(url):
    if not official(url):
        return False
    parts = urlsplit(url)
    return (parts.path == '/pcm/download' and not parts.fragment
            and re.fullmatch(r'seqNo=[0-9]{10}', parts.query) is not None)

def case_url(case_id, kind, archive=False, past=False):
    if not ID_PATTERN.fullmatch(case_id):
        raise ValueError(f'Invalid case ID: {case_id}')
    path, cls, mode = KINDS[kind]
    query = {'CLASSNAME': cls, 'Mode': '2' if past and kind == 'result' else mode, 'id': case_id}
    if archive:
        if kind != 'notice':
            raise ValueError('Only notice pages have an archive route')
        query.update(bMode='2' if past else '1', bScreen='Pcm1040')
    return BASE + path + '?' + urlencode(query)


def case_ref(url):
    if not official(url):
        return None
    parts = urlsplit(url)
    query = {}
    for key, values in parse_qs(parts.query, keep_blank_values=True).items():
        key = key.lower()
        if key in query or len(values) != 1:
            return None
        query[key] = values[0]
    case_id = query.get('id', '')
    if not ID_PATTERN.fullmatch(case_id):
        return None
    for kind, (path, name, mode) in KINDS.items():
        if (parts.path in (path, '/servlet/Public') and
                query.get('classname', '').upper() == name and query.get('mode') in ((mode, '2') if kind == 'result' else (mode,))):
            return case_id, kind
    return None


def archive_context(url):
    query = parse_qs(urlsplit(url).query)
    return tuple(query.get('bMode', [])), tuple(query.get('bScreen', []))


def result_mode(url):
    return next((v[0] for k,v in parse_qs(urlsplit(url).query).items() if k.lower()=='mode'), '')


RSS = '{http://purl.org/rss/1.0/}'
RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'
DC = '{http://purl.org/dc/elements/1.1/}'


def single(parent, tag):
    nodes = parent.findall(tag)
    if len(nodes) != 1:
        raise ValueError(f'Expected one RSS element: {tag}')
    return nodes[0]


def feed_items(raw, kind):
    root = ET.fromstring(raw)
    if root.tag != RDF+'RDF':
        raise ValueError('Expected RSS 1.0 RDF document')
    channel = single(root, RSS+'channel')
    if channel.get(RDF+'about') != FEEDS[kind]:
        raise ValueError('RSS channel URL mismatch')
    for name in ('title','description','link'):
        node = single(channel, RSS+name)
        if len(node) or not (node.text or '').strip():
            raise ValueError(f'Invalid RSS channel {name}')
    seq = single(single(channel,RSS+'items'), RDF+'Seq')
    urls = []
    for entry in seq:
        url = entry.get(RDF+'resource')
        if entry.tag != RDF+'li' or not url or len(entry):
            raise ValueError('Invalid RSS sequence entry')
        urls.append(url)
    refs, links = [], []
    for item in root.findall(RSS+'item'):
        for tag in (RSS+'title', RSS+'link', RSS+'description', DC+'date'):
            node = single(item,tag)
            if len(node) or (tag != RSS+'description' and not (node.text or '').strip()):
                raise ValueError(f'Invalid RSS item element: {tag}')
        url = single(item,RSS+'link').text.strip()
        ref = case_ref(url)
        if item.get(RDF+'about') != url or not ref or ref[1] != kind:
            raise ValueError(f'Invalid {kind} RSS item identity: {url}')
        links.append(url)
        refs.append((*ref, ET.tostring(item,encoding='unicode')))
    if links != urls or len(list(root.iter(RSS+'item'))) != len(refs):
        raise ValueError('RSS sequence and items mismatch')
    return refs


def feed_cases(raw, kind):
    return list(dict.fromkeys((case_id, k) for case_id, k, _ in feed_items(raw, kind)))


def clean(value):
    return ' '.join(value.split())


def field_name(label):
    label = clean(label)
    if label == '問合せ先 （所管省庁・部局名等）':
        return '問合せ先（所管省庁・部局名等）'
    if label in ('電話','Tel','電話番号'):
        return '電話番号'
    return label


DATE_FIELDS = {'案の公示日', '結果の公示日', '対象が定められた日', '命令等の公布日'}
DATETIME_FIELDS = {'受付開始日時', '受付締切日時'}
JST = timezone(timedelta(hours=9))


def typed_fields(fields):
    result = {}
    for key, raw in fields.items():
        if key == '提出意見数':
            text = raw.strip()
            result[key] = int(text.replace(',', '')) if re.fullmatch(r'[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+', text) else None
        elif key in DATE_FIELDS | DATETIME_FIELDS:
            date = r'([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日'
            slash = r'([0-9]{4})/([0-9]{1,2})/([0-9]{1,2})'
            suffix = r'\s*([0-9]{1,2})時([0-9]{1,2})分' if key in DATETIME_FIELDS else ''
            slash_suffix = r'\s+([0-9]{1,2}):([0-9]{2})' if key in DATETIME_FIELDS else ''
            match = re.fullmatch(date+suffix, raw.strip()) or re.fullmatch(slash+slash_suffix, raw.strip())
            result[key] = None
            if match:
                try:
                    value = datetime(*map(int, match.groups()), tzinfo=JST)
                    result[key] = value.isoformat() if key in DATETIME_FIELDS else value.date().isoformat()
                except ValueError:
                    pass  # Invalid/unknown source value is retained in fields.
    return result


def detail_metadata(raw):
    return {'new': bool(BeautifulSoup(raw, 'html.parser').select_one('.egovui-new'))}


def related_notice_link(link, url, case_id):
    href = link.get('href', '').strip()
    onclick = link.get('onclick', '').strip()
    match = re.fullmatch(r"send\(\s*['\"]sendDetails['\"]\s*,\s*['\"]([0-9]{9})['\"]\s*\)\s*;?", onclick)
    if onclick and not match and not re.fullmatch(r"checkClick\(\s*['\"]file_[0-9]+['\"]\s*,\s*[0-9]+\s*\)\s*;?", onclick):
        raise ValueError(f'Unknown related notice handler: {onclick}')
    if match and match[1] != case_id:
        raise ValueError(f'Related notice identity mismatch: {match[1]}; expected {case_id}')
    if href == 'javascript:void(0)' and match:
        return True
    if case_ref(urljoin(url, href)) == (case_id, 'notice'):
        return True
    raise ValueError(f'Related notice identity mismatch or unknown route: {href}; expected {case_id}')


def field_text(node):
    # Only explicit br elements introduce a new line; source indentation does not.
    lines = [[]]
    for part in node.descendants:
        if isinstance(part, Tag) and part.name == 'br':
            lines.append([])
        elif type(part) in (NavigableString, CData) and clean(str(part)):
            lines[-1].append(clean(str(part)))
    return '\n'.join(' '.join(line) for line in lines).strip()


def document_link(a, section, target):
    badges = a.parent.select(':scope > .egovui-badge')
    if len(badges) > 1:
        raise ValueError(f'Ambiguous declared document format: {target}')
    return {'section':section, 'label':clean(a.get_text(' ',strip=True)), 'url':target,
            'declared_format':clean(badges[0].get_text(' ',strip=True)) if badges else None}


def parse_detail(raw, url, case_id, kind):
    soup = BeautifulSoup(raw, 'html.parser')
    if 'システムエラーが発生しました' in soup.get_text(' ', strip=True):
        raise ValueError(f'公式システムエラー: {case_id} {kind} {url}')
    for badge in soup.select('.egovui-new'):
        badge.decompose()
    headings = soup.find_all('h1')
    if len(headings) != 1:
        raise ValueError(f'Expected one case heading: {case_id} {kind} {url}; actual={len(headings)}')
    title = clean(headings[0].get_text(' ', strip=True))
    fields = {}
    documents = []
    references = []
    related_notice = False
    groups = []
    for row in soup.find_all('tr'):
        cells = row.find_all(['th','td'], recursive=False)
        if not cells or not clean(row.get_text(' ', strip=True)):
            continue
        if len(cells) == 2 and cells[0].name == 'td' and cells[1].name == 'td':
            groups.append((cells[0], cells[1:]))
            continue
        if cells[0].name != 'th':
            raise ValueError('Unrecognized nonempty table row')
        label = None
        values = []
        for cell in cells:
            if cell.name == 'th':
                if label is not None:
                    if not values: raise ValueError('Table heading without value')
                    groups.append((label, values))
                label, values = cell, []
            else:
                values.append(cell)
        if not values: raise ValueError('Table heading without value')
        groups.append((label, values))
    seen_links = set()
    for label, values in groups:
        key = field_name(label.get_text(' ', strip=True))
        if not key:
            raise ValueError("Nonempty table row without field label")
        text = '\n'.join(field_text(value) for value in values)
        links = [a for value in values for a in value.find_all('a',href=True)]
        seen_links.update(id(a) for a in links)
        if key in fields and fields[key] != (text.splitlines() if key == 'カテゴリー' else text):
            raise ValueError(f'Duplicate field: {key}')
        fields[key] = text.splitlines() if key == 'カテゴリー' else text
        if key == '公募時の内容':
            related = [link for link in links if '公募時の画面' in clean(link.get_text(' ',strip=True)) or case_ref(urljoin(url,link['href']))]
            if '公募時の画面' in text and not related:
                raise ValueError('Related notice reference has no link')
            for link in related:
                related_notice_link(link,url,case_id)
                related_notice = True
        for a in links:
            href = a['href'].strip()
            if not href or href.startswith('#'):
                continue
            target = urljoin(url, href)
            if urlsplit(target).scheme not in ('https','http'):
                if key == '公募時の内容' and a in related:
                    references.append({'section':key,'label':clean(a.get_text(' ',strip=True)),'url':href,'role':'case','onclick':a.get('onclick','')})
                    continue
                raise ValueError(f'Unrecognized document link: {href}')
            ref = case_ref(target)
            if ref:
                if ref == (case_id,'notice'):
                    related_notice = True
                references.append({**document_link(a,key,target),'role':'case'})
            elif download_url(target):
                documents.append(document_link(a,key,target))
            elif not official(target):
                references.append({**document_link(a,key,target),'role':'external'})
            elif urlsplit(target).path in ('/servlet/Public','/pcm/list','/pcm/1050','/') and not urlsplit(target).query and not document_link(a,key,target)['declared_format']:
                references.append({**document_link(a,key,target),'role':'navigation'})
            else:
                raise ValueError(f'Unclassified official link: {target}')
    for a in soup.find_all('a', href=True):
        target = urljoin(url,a['href'])
        if id(a) not in seen_links and official(target) and urlsplit(target).path == '/pcm/download':
            if not download_url(target):
                raise ValueError(f'Invalid download link: {target}')
            documents.append(document_link(a,'表外資料',target))
    if not title or fields.get('案件番号') != case_id:
        raise ValueError(f'Case identity mismatch: expected {case_id}, actual {fields.get("案件番号")!r}; {kind} {url}; heading={title!r}')
    if kind == 'result' and '結果の公示日' not in fields:
        raise ValueError('Result page missing publication field')
    if kind == 'notice' and '結果の公示日' in fields:
        raise ValueError('Unexpected result page')
    statuses = soup.select('.egovui-detail-comment-status')
    if len(statuses)>1: raise ValueError('Multiple detail status elements')
    status = clean(statuses[0].get_text(' ',strip=True)) if statuses else None
    return {'id':case_id,'kind':kind,'url':url,'title':title,'status':status,'fields':fields,'typed_fields':typed_fields(fields),'documents':documents,'references':references,'related_notice':related_notice}


def list_occurrences(text):
    return re.findall(r'案件番号\s*([0-9]{9})(?![0-9])', text)


def list_ids(text):
    return list(dict.fromkeys(list_occurrences(text)))


def rss_metadata(xml):
    root = ET.fromstring(xml)
    def element(node):
        return {'tag':node.tag,'attributes':node.attrib,'text':node.text,'tail':node.tail,
                'children':[element(child) for child in node]}
    data = {'element':element(root),'fields':{},'raw_lines':[]}
    for key in ('title','link','description','date','pubDate'):
        nodes = [n for n in root if n.tag.split('}')[-1]==key]
        if len(nodes)==1:
            data[key] = nodes[0].get('href') or nodes[0].text or ''
    description = BeautifulSoup(data.get('description',''),'html.parser')
    for br in description.find_all('br'): br.replace_with('\n')
    current = None
    for line in description.get_text().splitlines():
        line = line.strip()
        if not line:
            continue
        key, sep, value = line.partition('：')
        if not sep:
            match = re.fullmatch(r'(電話|Tel|電話番号|代表番号):(.*)', line)
            if match:
                key, value = match.groups()
                sep = ':'
        key = field_name(key)
        if sep and key:
            current = key
        elif current is not None:
            key, value = current, line
        else:
            data['raw_lines'].append(line)
            continue
        fields = data['fields']
        if key == 'カテゴリー':
            fields.setdefault(key, [])
            if value:
                fields[key].append(value)
        elif key in fields:
            fields[key] += '\n' + value
        else:
            fields[key] = value
    data['typed_fields'] = typed_fields(data['fields'])
    return data


def list_metadata(html, tab):
    soup = BeautifulSoup(html,'html.parser')
    rows = []
    for card in soup.select('.egovui-link-area-cursor'):
        new = bool(card.select_one('.egovui-new'))
        for badge in card.select('.egovui-new'):
            badge.decompose()
        fields = {}
        for item in card.select('.egovui-comment-detail'):
            label = item.find('span',recursive=False)
            if label is None: raise ValueError('List field missing label')
            key = field_name(label.get_text(' ',strip=True))
            label.extract()
            if not key or key in fields: raise ValueError(f'Invalid list field: {key}')
            fields[key] = clean(item.get_text(' ',strip=True))
        heading = card.select_one('h2')
        statuses = card.select('.egovui-comment-status')
        match = re.search(r"\.action\s*=\s*'([^']+)'",card.get('onclick',''))
        url = urljoin(BASE,match[1]) if match else ''
        kind = 'notice' if tab=='notice' else 'result'
        if not heading or not fields.get('案件番号') or len(statuses)>1 or case_ref(url)!=(fields['案件番号'],kind) or result_mode(url)!=str({'notice':0,'result':1,'past':2}[tab]):
            raise ValueError(f'Invalid listing identity or structure: {fields}')
        required={'案件番号','所管省庁'} | ({'案の公示日','受付締切日時'} if tab=='notice' else {'結果の公示日','提出意見数'})
        if tab=='past': required.add('案の公示日')
        categories=[clean(x.get_text(' ',strip=True)) for x in card.select('.egovui-list-tags .egovui-badge')]
        if not required.issubset(fields) or not categories or not clean(heading.get_text(' ',strip=True)):
            raise ValueError(f'Missing listing metadata: {fields}')
        fields['カテゴリー']=categories
        rows.append({'title':clean(heading.get_text(' ',strip=True)),
                     'status':clean(statuses[0].get_text(' ',strip=True)) if statuses else None,
                     'new':new,'fields':fields,'typed_fields':typed_fields(fields),'detail_url':url})
    return rows


MEDIA = {'pdf':{'application/pdf'},'docx':{'application/vnd.openxmlformats-officedocument.wordprocessingml.document'},
         'xlsx':{'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'},
         'pptx':{'application/vnd.openxmlformats-officedocument.presentationml.presentation'},
         'ole':{'application/msword','application/vnd.ms-excel','application/vnd.ms-powerpoint'},
         'zip':{'application/zip','application/x-zip-compressed'},
         'odt':{'application/vnd.oasis.opendocument.text'},'ods':{'application/vnd.oasis.opendocument.spreadsheet'},
         'png':{'image/png'},'jpeg':{'image/jpeg'},'gif':{'image/gif'},'txt':{'text/plain'}}
DECLARED = {'PDF':{'pdf'},'Word':{'docx','ole'},'Excel':{'xlsx','ole'},'PowerPoint':{'pptx','ole'},
            'ZIP':{'zip'},'PNG':{'png'},'JPEG':{'jpeg'},'GIF':{'gif'},'ODT':{'odt'},'ODS':{'ods'},'TXT':{'txt'}}
GENERIC = {'application/octet-stream','application/octetstream'}


def text_document(body):
    for encoding in ('utf-8-sig','cp932'):
        try:
            text = body.decode(encoding)
        except UnicodeError:
            continue
        if not text.strip() or any(unicodedata.category(c) in ('Cc','Cs') and c not in '\r\n\t' for c in text):
            continue
        if text.lstrip().startswith('<'):
            continue
        if text.lstrip().startswith(('{','[')):
            try:
                value=json.loads(text)
            except ValueError:
                pass
            else:
                if isinstance(value,(dict,list)): continue
        return True
    return False


def detect_document(body, media, url, declared=(), filename=None):
    fmt = None
    for signature, kind in ((b'%PDF-','pdf'),(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1','ole'),
                            (b'\x89PNG\r\n\x1a\n','png'),(b'\xff\xd8\xff','jpeg'),(b'GIF87a','gif'),(b'GIF89a','gif')):
        if body.startswith(signature): fmt=kind; break
    if body.startswith(b'PK\x03\x04'):
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                names=set(archive.namelist())
                candidates=[kind for name,kind in [('word/document.xml','docx'),('xl/workbook.xml','xlsx'),('ppt/presentation.xml','pptx')] if name in names and '[Content_Types].xml' in names]
                if 'mimetype' in names and archive.getinfo('mimetype').file_size<=128:
                    mime=archive.read('mimetype').decode('ascii')
                    candidates.extend(k for k in ('odt','ods') if mime in MEDIA[k])
                if len(candidates)<=1: fmt=candidates[0] if candidates else 'zip'
        except (zipfile.BadZipFile,UnicodeError,RuntimeError,OSError,NotImplementedError): pass
    if fmt is None and download_url(url) and media == 'text/plain' and set(declared) == {'TXT'} and filename and filename.lower().endswith('.txt') and text_document(body):
        fmt = 'txt'
    compatible = fmt and (media in MEDIA[fmt] or media in GENERIC)
    if compatible and all(fmt in DECLARED.get(label,set()) for label in declared if label):
        # Known MIME also must agree with the declared legacy Office type.
        ole_types={'Word':'application/msword','Excel':'application/vnd.ms-excel','PowerPoint':'application/vnd.ms-powerpoint'}
        if fmt!='ole' or media in GENERIC or all(ole_types.get(label)==media for label in declared if label):
            return fmt
    raise ValueError(f'Invalid or unsupported attachment format: {url}; MIME={media}; detected={fmt}; declared={sorted(label for label in declared if label)}')
