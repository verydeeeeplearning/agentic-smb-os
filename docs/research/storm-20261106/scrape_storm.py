"""Archive only the published document tree observed in the user's browser."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, unquote, quote
from urllib.request import Request, urlopen
import json
import posixpath

BASE = 'https://d46c9b84-f4e0-4fde-92b6-e668a941262d.frame.claudeusercontent.com/_f/1793957377-3400/'
ROOT = Path(__file__).resolve().parent
HTML_ROOT = ROOT / 'html'
TEXT_ROOT = ROOT / 'text'
PAGE_LIMIT = 200


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.assets = []
        self.text = []
        self.hidden = 0
        self.in_title = False
        self.title = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag == 'title':
            self.in_title = True
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'img' and attrs.get('src'):
            self.assets.append(attrs['src'])
        if tag == 'link' and attrs.get('href') and 'stylesheet' in attrs.get('rel', ''):
            self.assets.append(attrs['href'])
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'div', 'section', 'tr', 'li', 'pre', 'br'):
            self.text.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        if tag == 'title':
            self.in_title = False
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'div', 'section', 'tr', 'li', 'pre'):
            self.text.append('\n')
        if tag in ('td', 'th'):
            self.text.append('\t')

    def handle_data(self, text):
        if self.in_title:
            self.title.append(text)
        if not self.hidden:
            self.text.append(text)

    def plain_text(self):
        lines = [line.strip() for line in ''.join(self.text).splitlines()]
        return '\n'.join(line for line in lines if line) + '\n'


def scoped_url(current, href):
    url = urlsplit(urljoin(current, href))
    base = urlsplit(BASE)
    path = posixpath.normpath(unquote(url.path))
    if url.scheme != 'https' or url.netloc != base.netloc or not path.startswith(base.path):
        return None
    return urlunsplit(('https', url.netloc, quote(path, safe="/:@-._~!$&'()*+,;="), '', ''))


def destination(url):
    relative = unquote(urlsplit(url).path)[len(urlsplit(BASE).path):]
    target = (HTML_ROOT / relative).resolve()
    assert target.is_relative_to(HTML_ROOT.resolve())
    return target


def fetch(url):
    target = destination(url)
    with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=25) as response:
        final = response.geturl()
        if scoped_url(url, final) != final:
            raise ValueError('Redirect left the published document tree')
        data = response.read(30 * 1024 * 1024 + 1)
        if len(data) > 30 * 1024 * 1024:
            raise ValueError('Resource exceeds archive size bound')
        content_type = response.headers.get('Content-Type', '')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return data, content_type, target


def self_check():
    assert scoped_url(BASE + 'p/a.html', '../index.html') == BASE + 'index.html'
    assert scoped_url(BASE, 'https://example.com/a.html') is None
    assert scoped_url(BASE, '../../outside.html') is None
    d = Document()
    d.feed('<title>T</title><script>hidden()</script><p>Hello</p><a href="x.html">Link</a>')
    assert 'hidden()' not in d.plain_text() and d.links == ['x.html']


def main():
    self_check()
    HTML_ROOT.mkdir(parents=True, exist_ok=True)
    TEXT_ROOT.mkdir(parents=True, exist_ok=True)
    queue = deque([BASE + 'index.html'])
    seen = set()
    asset_urls = set()
    records = []
    failures = []
    external_links = set()
    while queue and len(seen) < PAGE_LIMIT:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        try:
            data, content_type, target = fetch(url)
            if 'text/html' not in content_type:
                raise ValueError('Expected HTML document')
            doc = Document()
            doc.feed(data.decode('utf-8'))
            relative = target.relative_to(HTML_ROOT)
            text_path = TEXT_ROOT / relative.with_suffix('.txt')
            text_path.parent.mkdir(parents=True, exist_ok=True)
            text_path.write_text(doc.plain_text(), encoding='utf-8')
            records.append({'url': url, 'path': target.relative_to(ROOT).as_posix(), 'text_path': text_path.relative_to(ROOT).as_posix(), 'title': ''.join(doc.title), 'bytes': len(data), 'sha256': sha256(data).hexdigest()})
            for href in doc.links:
                linked = scoped_url(url, href)
                if linked and urlsplit(linked).path.endswith('.html') and linked not in seen:
                    queue.append(linked)
                elif linked and Path(urlsplit(linked).path).suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp', '.svg', '.css', '.json', '.md', '.txt', '.csv', '.pdf'):
                    asset_urls.add(linked)
                elif not linked and href.startswith(('http://', 'https://')):
                    external_links.add(href)
            for href in doc.assets:
                linked = scoped_url(url, href)
                if linked:
                    asset_urls.add(linked)
        except Exception as error:
            failures.append({'url': url, 'phase': 'html', 'error': str(error)})
        if len(seen) % 10 == 0:
            print(json.dumps({'html_saved': len(records), 'queued': len(queue), 'failures': len(failures)}), flush=True)
    if queue:
        failures.append({'phase': 'html', 'error': 'Document count bound reached', 'remaining': len(queue)})
    (ROOT / 'pages.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')

    def acquire_asset(url):
        try:
            data, content_type, target = fetch(url)
            return {'url': url, 'path': target.relative_to(ROOT).as_posix(), 'content_type': content_type, 'bytes': len(data), 'sha256': sha256(data).hexdigest()}
        except Exception as error:
            return {'url': url, 'phase': 'asset', 'error': str(error)}

    assets = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(acquire_asset, sorted(asset_urls)):
            if 'error' in result:
                failures.append(result)
            else:
                assets.append(result)
    manifest = {'source_artifact': 'https://claude.ai/artifact/TEQFyKxtVk2fKDzYpuUNct', 'observed_browser_base': BASE, 'captured_at_utc': datetime.now(timezone.utc).isoformat(), 'method': 'Browser-confirmed published links; static document and referenced-asset archive. No live STORM calls.', 'html_count': len(records), 'asset_count': len(assets), 'failure_count': len(failures), 'pages': records, 'assets': assets, 'failures': failures, 'external_links_not_fetched': sorted(external_links)}
    (ROOT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'html_count': len(records), 'asset_count': len(assets), 'failure_count': len(failures), 'manifest': str(ROOT / 'manifest.json')}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
