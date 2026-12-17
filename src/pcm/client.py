"""Rate-limited official RSS HTTP client."""
import math
import time
from urllib.request import Request, HTTPRedirectHandler, build_opener
from . import __version__
from .parser import FEEDS


def request_identity(url):
    if url in FEEDS.values():
        return ('rss', url)
    return None


class OfficialRedirect(HTTPRedirectHandler):
    def __init__(self, wait):
        self.wait = wait

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        identity = request_identity(req.full_url)
        if identity is None or request_identity(newurl) != identity:
            raise ValueError(f'Redirect outside request scope: {newurl}')
        redirect = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirect is not None:
            self.wait()
        return redirect


class Client:
    def __init__(self, delay=2):
        if not math.isfinite(delay) or delay < 2:
            raise ValueError('Request interval must be >= 2 seconds')
        self.delay = delay
        self.last = None
        self.opener = build_opener(OfficialRedirect(self.wait))

    def wait(self):
        if self.last is not None:
            time.sleep(max(0, self.delay - (time.monotonic() - self.last)))
        self.last = time.monotonic()

    def get(self, url, limit=8*1024*1024):
        identity = request_identity(url)
        if identity is None:
            raise ValueError(f'URL outside RSS request scope: {url}')
        self.wait()
        request = Request(url, headers={'User-Agent': f'egov-public-comment-rss-collector/{__version__} (RSS collection client)'})
        with self.opener.open(request, timeout=45) as response:
            if request_identity(response.geturl()) != identity:
                raise ValueError(f'Unexpected response URL: {url} -> {response.geturl()}')
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError(f'Response exceeds {limit} bytes: {url}')
            return raw, response.headers.get_content_type()
