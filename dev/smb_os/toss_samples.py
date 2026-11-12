"""Hand over samples of a real Toss Place store, in one command and without giving away anything private.

A person runs this once on their own computer with the keys of a test store. It reads the store with GET requests only, keeps
the original responses in a folder of their own (``raw/``, with personal data in it), and writes two things that are safe to
hand over: ``samples/`` (the same responses with every field the adapter does not read removed and every identifier replaced)
and ``report.md`` (what the store's data looks like next to what the adapter expects). Nothing leaves the computer.

    python dev/smb_os/toss_samples.py                 # the last 7 days, asking for the store number and the keys
    python dev/smb_os/toss_samples.py --date 2026-11-11
    python dev/smb_os/toss_samples.py --rehearse      # the same steps against a fake store inside this computer

The keys can also come from TOSS_MERCHANT_ID, TOSS_ACCESS_KEY and TOSS_SECRET_KEY, or from a key file of the person's own
(``NAME=value`` lines; ``toss.env`` in the output folder, or ``--env-file``). This command only reads that file. It never writes a
key, never prints one and never puts one into an error message. The exit code says how the run ended: 0 done, 1 the provider could
not be read, 2 wrong input, 3 stopped by the person, 4 a safety check found something that must not be handed over (everything is
removed), 5 unexpected.
"""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import getpass
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

import pos_adapters
import pos_contract
from pos_contract import ProviderError, rules
from toss_place import (DINING_OPTIONS, ITEM_STATES, MAX_INTEGER, ORDER_STATES, OPENAPI_VERSION, PAYMENT_STATES, PRICE_TYPES, ROOT,
                        SOURCE_TYPES)
from toss_sample_sanitizer import SAMPLE_MERCHANT, Sanitizer, diagnose_item, diagnose_order, shape_of

TOOL = 'toss_samples@1'
DEFAULT_OUTPUT = ROOT / '.local/smb-os/stage6'
KST = timezone(timedelta(hours=9))
DEFAULT_DAYS = 7
KEY_FILE_NAME = 'toss.env'   # looked for in the output folder; the file is the person's own, this command only reads it
CREDENTIAL_NAMES = ('TOSS_MERCHANT_ID', 'TOSS_ACCESS_KEY', 'TOSS_SECRET_KEY')
EXIT_DONE, EXIT_PROVIDER, EXIT_INPUT, EXIT_STOPPED, EXIT_UNSAFE, EXIT_UNEXPECTED = 0, 1, 2, 3, 4, 5

# What the adapter is written for, by the path of the field in the shape report.
EXPECTED_STATUSES = {
    'orderState': ORDER_STATES, 'lineItems[].diningOption': DINING_OPTIONS, 'lineItems[].itemPrice.priceType': PRICE_TYPES,
    'payments[].state': PAYMENT_STATES, 'payments[].sourceType': SOURCE_TYPES,
}
EXPECTED_ITEM_STATUSES = {'state': ITEM_STATES, 'price.priceType': PRICE_TYPES}
READINESS_TEXT = {
    'ready': '판매 주문으로 만들 수 있음', 'cancelled': '취소된 주문', 'open': '아직 진행 중인 주문', 'no_lines': '상품 줄이 없음',
    'unsupported_price': '가격 방식(FIXED 외)을 지원하지 않음', 'amount_review': '금액이 맞지 않아 확인이 필요함',
    'payment_review': '결제 금액이 맞지 않아 확인이 필요함', 'code_missing': '상품 코드가 없음', 'mapping_required': '상품 대응이 필요함',
}


class InputError(Exception):
    """What the person typed cannot be used. The text says what to change and never repeats a key."""


# --- input --------------------------------------------------------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse repeats the value it could not read. A key pasted in the wrong place must not be printed back."""
        raise InputError('명령 옵션을 해석하지 못했습니다. 입력한 값은 화면에 다시 표시하지 않습니다. 사용법은 --help로 확인합니다.')


def parse_args(argv):
    parser = _Parser(prog='toss_samples.py', description='토스플레이스 시험 매장의 표본을 읽기 전용으로 만듭니다.')
    window = parser.add_mutually_exclusive_group()
    window.add_argument('--days', type=int, help='최근 N일(오늘 포함, 한국 시간, 1~31). 기본 7')
    window.add_argument('--date', help='하루(한국 시간). 예: 2026-11-11')
    window.add_argument('--from', dest='window_from', help='시작 시각. 시간대 포함. 예: 2026-11-06T00:00:00+09:00')
    parser.add_argument('--to', dest='window_to', help='끝 시각(--from과 함께)')
    parser.add_argument('--yes', action='store_true', help='조회 범위 확인 질문을 건너뜁니다.')
    parser.add_argument('--purge-raw', action='store_true', help='끝나면 원문 폴더(개인정보 포함)를 지웁니다.')
    parser.add_argument('--rehearse', action='store_true', help='이 컴퓨터 안의 가상 매장으로 연습합니다. 키가 필요 없습니다.')
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT, help='결과 폴더. 기본 .local/smb-os/stage6')
    parser.add_argument('--env-file', type=Path, help='키 파일(NAME=값 형식). 없으면 결과 폴더의 toss.env가 있을 때 읽습니다.')
    parser.add_argument('--page-size', type=int, default=100, help='한 번에 읽는 개수(1~500). 기본 100')
    args = parser.parse_args(argv)
    if not 1 <= args.page_size <= 500:
        raise InputError('한 번에 읽는 개수는 1에서 500 사이로 입력합니다.')
    return args


def _instant(text):
    try:
        return datetime.fromisoformat(pos_contract.stamp(text).replace('Z', '+00:00'))
    except ValueError:
        raise InputError('시각은 시간대를 포함해 입력합니다. 예: 2026-11-06T00:00:00+09:00 또는 2026-11-06T00:00:00Z') from None


def _text(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def resolve_window(args, now):
    """The two ends of the collection window as UTC texts. Raises InputError for a window the server would refuse."""
    if args.window_to and not args.window_from:
        raise InputError('--to는 --from과 함께 입력합니다.')
    if args.window_from:
        if not args.window_to:
            raise InputError('--from을 쓸 때는 --to도 입력합니다.')
        start, end = _instant(args.window_from), _instant(args.window_to)
    elif args.date:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', args.date):
            raise InputError('날짜는 2026-11-11 형식으로 입력합니다.')
        try:
            start = datetime.strptime(args.date, '%Y-%m-%d').replace(tzinfo=KST)
        except ValueError:
            raise InputError('없는 날짜입니다. 2026-11-11 형식으로 입력합니다.') from None
        end = start + timedelta(days=1)
    else:
        days = DEFAULT_DAYS if args.days is None else args.days
        if not 1 <= days <= rules.MAX_WINDOW.days:
            raise InputError('일수는 1에서 %d 사이로 입력합니다.' % rules.MAX_WINDOW.days)
        start = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
        end = now
    if end <= start:
        raise InputError('끝 시각이 시작 시각보다 늦어야 합니다.')
    if end - start > rules.MAX_WINDOW:
        raise InputError('조회 범위는 최대 %d일입니다.' % rules.MAX_WINDOW.days)
    return _text(start), _text(end)


def load_key_file(path):
    """The values a key file gives, by name. It is plain text: ``NAME=value`` lines, ``#`` comments and blank lines. An empty value
    counts as not given, a name this command does not use is ignored, and a line that is no assignment is refused by its number."""
    try:
        lines = Path(path).read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeDecodeError):
        # The path is what the person typed for --env-file and a key can end up there, so it is not repeated.
        raise InputError('키 파일을 읽지 못했습니다. 파일 이름이 toss.env인지(toss.env.txt가 아닌지), UTF-8 텍스트로 저장했는지 확인합니다.') from None
    values = {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name, separator, value = line.removeprefix('export ').partition('=')
        name, value = name.strip(), value.strip()
        if not separator or not name:
            raise InputError('키 파일의 %d번째 줄을 읽지 못했습니다. 한 줄에 NAME=값 하나씩 적습니다. 줄의 내용은 화면에 표시하지 않습니다.' % number)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1].strip()
        if name in CREDENTIAL_NAMES and value:
            values[name] = value
    return values


def _credential_source(args, environ, say):
    """The environment first, then the key file. What is still missing is asked for by ``read_credentials``."""
    source = {name: environ[name] for name in CREDENTIAL_NAMES if name in environ}
    path = args.env_file or args.output / KEY_FILE_NAME
    if not args.env_file and not path.is_file():
        return source
    given = {name: value for name, value in load_key_file(path).items() if name not in source}
    if given:
        say('키 파일에서 %d개 값을 읽었습니다: %s (평문 파일입니다. 사용이 끝나면 직접 삭제해 주세요.)' % (len(given), path))
    return source | given


def read_credentials(environ, ask, ask_secret):
    """(store number, access key, secret key). Each comes from the environment, or is asked for; the keys are asked for without an echo."""
    def value(name, prompt, asker):
        if name in environ:
            return environ[name].strip()
        try:
            return asker(prompt).strip()
        except EOFError:   # no terminal to type into, for example a scheduled task
            raise InputError('입력을 받을 수 없습니다. 매장 번호와 키는 키 파일(결과 폴더의 toss.env)이나 환경변수 '
                             'TOSS_MERCHANT_ID, TOSS_ACCESS_KEY, TOSS_SECRET_KEY로도 넘길 수 있습니다.') from None

    merchant = value('TOSS_MERCHANT_ID', '매장 번호(merchantId): ', ask)
    if not re.fullmatch(r'[1-9][0-9]{0,18}', merchant) or int(merchant) > MAX_INTEGER:
        raise InputError('매장 번호는 숫자만 입력합니다. 토스 POS 로그인에 쓰는 매장고유번호와 다른 값이며, 개발자센터의 테스트 가맹점 정보에서 확인합니다.')
    keys = []
    for label, name in (('Access Key', 'TOSS_ACCESS_KEY'), ('Access Secret', 'TOSS_SECRET_KEY')):
        key = value(name, '%s (입력해도 화면에 보이지 않습니다): ' % label, ask_secret)
        if not key:
            raise InputError('%s가 비어 있습니다.' % label)
        if not re.fullmatch(r'[\x21-\x7e]{1,4096}', key):
            raise InputError('%s에 보이지 않는 문자, 공백, 한글이 들어 있습니다. 다시 복사해 붙여 넣어 주세요.' % label)
        keys.append(key)
    return merchant, keys[0], keys[1]


def explain(error):
    """What the person should check, for each way the provider could not be read."""
    code = error.code
    if code == 'auth_error':
        return ('토스플레이스가 키를 받아 주지 않았습니다. 다음을 확인합니다. (1) Access Key와 Access Secret을 다시 복사했는지, '
                '(2) 개발자센터의 테스트 가맹점 관리에서 이 앱 사용이 켜져 있는지, (3) 키를 만든 애플리케이션이 이 매장에 연결되어 있는지.')
    if code == 'merchant_binding_mismatch' or (code == 'provider_request_rejected' and error.status == 404):
        return ('입력한 매장 번호를 토스플레이스가 찾지 못했거나 다른 매장으로 답했습니다. 매장 번호는 POS 로그인에 쓰는 매장고유번호가 아니라 '
                'Open API용 merchantId입니다. 개발자센터의 테스트 가맹점 정보에서 다시 확인합니다.')
    if code == 'rate_limited':
        wait = error.retry_after_seconds
        return '호출 한도에 걸렸습니다. %s 다시 실행합니다.' % ('%d초 뒤에' % wait if wait is not None else '잠시 뒤에')
    if code == 'transport_unavailable':
        return '토스플레이스에 연결하지 못했습니다. 인터넷 연결과 회사 방화벽을 확인한 뒤 다시 실행합니다.'
    if code == 'provider_unavailable':
        return '토스플레이스가 일시적으로 응답하지 못했습니다. 잠시 후 다시 실행합니다.'
    return '토스플레이스를 읽지 못했습니다. 원인 코드: %s (HTTP %s). 이 코드를 Claude에게 알려 주세요.' % (code, error.status or '없음')


# --- the run ------------------------------------------------------------------------------------------------------------------

def run(argv, *, ask=input, ask_secret=getpass.getpass, say=print, environ=None, now=None, mock=None):
    environ = os.environ if environ is None else environ
    now = now or datetime.now(timezone.utc)
    server = directory = None
    code = EXIT_UNEXPECTED   # what remains if the run is interrupted
    try:
        args = parse_args(argv)
        if args.rehearse:
            server = _start_rehearsal_server()
            mock = {'port': server.server_port}
            import mock_toss_place
            window = (mock_toss_place.WINDOW_FROM, mock_toss_place.WINDOW_TO)
            merchant, access, secret = mock_toss_place.MERCHANT_REF, mock_toss_place.ACCESS_KEY, mock_toss_place.SECRET_KEY
            say('[연습 실행] 이 컴퓨터 안의 가상 매장으로만 실행합니다. 인터넷으로 아무것도 보내지 않습니다.')
        else:
            window = resolve_window(args, now)
            merchant, access, secret = read_credentials(_credential_source(args, environ, say), ask, ask_secret)
        _remove_interrupted(args.output, say)
        directory = _new_directory(args.output, now, args.rehearse)
        code = _execute(args, window, (merchant, access, secret), mock, directory, ask, say, now)
    except InputError as error:
        say(str(error))
        code = EXIT_INPUT
    except Exception as error:   # no traceback: an error text must never be the way a key or a personal value is printed
        say('예기치 않은 오류가 났습니다(%s). 만든 파일은 지웁니다. 이 오류 이름을 Claude에게 알려 주세요.' % type(error).__name__)
        code = EXIT_UNEXPECTED
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if code != EXIT_DONE and directory is not None:
            _remove(directory, say)
    return code


def _remove(directory, say, attempts=3):
    """Delete a folder and say so only if it is gone. On Windows another program can hold a file for a moment."""
    for attempt in range(attempts):
        shutil.rmtree(directory, ignore_errors=True)
        if not directory.exists():
            return
        time.sleep(0.3 * (attempt + 1))
    say('주의: 폴더를 완전히 지우지 못했습니다. 파일을 열고 있는 프로그램(미리보기, 백신, 편집기)을 닫고 직접 삭제합니다: %s' % directory)


def _move(source, target, attempts=5):
    """Move a file or folder. Windows refuses for a moment while a scanner or an indexer holds a file that was just written."""
    for attempt in range(attempts):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.3 * (attempt + 1))


def _remove_interrupted(output, say):
    """A run that was killed leaves its unchecked files in ``pending/``. They are removed before anything else is done."""
    for pending in sorted(output.glob('run-*/pending')):
        say('이전 실행이 중간에 끝나 남은 임시 폴더를 지웁니다.')
        _remove(pending, say)


def _start_rehearsal_server():
    import mock_toss_place
    server = mock_toss_place.MockTossServer(('127.0.0.1', 0), scenario='retail')
    threading.Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True).start()
    return server


def _new_directory(output, now, rehearsal):
    base = 'run-' + now.astimezone(KST).strftime('%Y%m%d-%H%M%S') + ('-rehearsal' if rehearsal else '')
    path, number = output / base, 1
    while path.exists():
        number += 1
        path = output / ('%s-%d' % (base, number))
    path.mkdir(parents=True)
    return path


def _kst(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(KST).strftime('%Y-%m-%d %H:%M')


def _execute(args, window, credentials, mock, directory, ask, say, now):
    merchant, access, secret = credentials
    mode = 'mock_contract' if mock else 'live_readonly'
    adapter = pos_adapters.build('toss_place', mode=mode, merchant_ref=merchant, credentials={'access_key': access, 'secret_key': secret},
                                 raw_directory=directory / 'raw', mock=mock)
    try:
        say('[1/4] 연결 확인')
        merchant_receipt = adapter.merchant()
        version = _version(adapter, (access, secret, merchant))
        say('      매장 조회에 성공했습니다. API 버전: %s' % (version['version'] or '확인하지 못함'))
        if version['matches'] is False:
            say('      주의: 어댑터는 %s 기준으로 만들었습니다. 규격이 바뀌었을 수 있어 결과에 반영합니다.' % OPENAPI_VERSION)
        say('[2/4] 조회 범위: %s ~ %s (한국 시간)' % (_kst(window[0]), _kst(window[1])))
        say('      읽기 전용입니다. GET 요청만 보내고 주문, 결제, 상품을 바꾸는 요청은 보내지 않습니다.')
        if not (args.yes or args.rehearse) and ask('      이 범위로 조회를 시작할까요? [y/N] ').strip().lower() not in ('y', 'yes'):
            say('조회하지 않고 끝냅니다. 만든 파일은 지웁니다.')
            return EXIT_STOPPED
        say('[3/4] 주문과 상품 읽기')
        orders = adapter.collect_orders(*window, page_size=args.page_size)
        catalog = adapter.collect_catalog(page_size=args.page_size)
    except ProviderError as error:
        say(explain(error))
        say('만든 파일은 지웁니다.')
        return EXIT_PROVIDER
    finally:
        adapter.close()

    say('[4/4] 표본 만들기와 점검')
    order_pages = [_success(directory, page['raw_hash']) for page in orders['pages']]   # cursor pages: {'items': [...], 'cursor': ...}
    raw = {'merchant': _success(directory, merchant_receipt['raw_hash']),
           'orders': [page['items'] for page in order_pages], 'cursors': [page['cursor'] for page in order_pages],
           'catalog': [_success(directory, page['raw_hash']) for page in catalog['pages']]}
    # Everything is written to pending/ first. A file reaches its final place only after the safety check has passed, so a run that
    # is killed in between leaves nothing that looks checked.
    staging = directory / 'pending'
    staging.mkdir()
    report = _build(mode, window, version, (merchant, orders, catalog), raw, staging, args, now)
    _write_report(staging, report)
    found = _leaks(staging, _forbidden(merchant, access, secret, raw))
    if found:
        say('안전 점검에서 넘기면 안 되는 값이 %d개 파일에 남은 것을 찾았습니다(%s). 만든 파일을 지웁니다. 이 메시지를 Claude에게 알려 주세요.'
            % (len(found), ', '.join(sorted(found))))
        return EXIT_UNSAFE
    for name in ('samples', 'report.json', 'report.md'):
        _move(staging / name, directory / name)
    staging.rmdir()
    if args.purge_raw:
        _remove(directory / 'raw', say)
    _summarize(report, directory, say, args.purge_raw)
    return EXIT_DONE


def _version(adapter, secrets):
    """What the provider says its version is. Text that holds a key or the store number is not a version and is never printed."""
    expects = OPENAPI_VERSION
    try:
        answer = adapter.api_version()
    except ProviderError as error:   # the version is a courtesy; a store can be read without it
        return {'version': None, 'fields': [], 'adapter_expects': expects, 'matches': None, 'error': error.code}
    version = answer['version']
    if version is not None and any(secret in version for secret in secrets):
        version = None
    fields = [name for name in answer['fields'] if not any(secret in name for secret in secrets)]
    return {'version': version, 'fields': fields, 'adapter_expects': expects,
            'matches': None if version is None else version == expects, 'error': None}


def _success(directory, raw_hash):
    return json.loads((directory / 'raw' / (raw_hash + '.json')).read_bytes())['success']


# --- the samples and the report -------------------------------------------------------------------------------------------------

def _build(mode, window, version, collected, raw, staging, args, now):
    merchant, orders, catalog = collected
    sanitizer = Sanitizer(merchant)
    differences = 0
    samples = staging / 'samples'
    samples.mkdir()
    files = {'merchant': 'merchant.json', 'orders': [], 'catalog': []}
    _write(samples / 'merchant.json', _answer(sanitizer.merchant(raw['merchant'])))
    for kind, pages, keep, diagnose in (('orders', raw['orders'], sanitizer.order, diagnose_order),
                                        ('catalog', raw['catalog'], sanitizer.item, diagnose_item)):
        for index, rows in enumerate(pages, 1):
            kept = [keep(row) for row in rows]
            differences += sum(diagnose(row) != diagnose(clean) for row, clean in zip(rows, kept))
            name = '%s-%04d.json' % (kind, index)
            # The orders come in cursor pages, the catalog in plain lists, as the provider sends them.
            _write(samples / name, _answer({'items': kept, 'cursor': sanitizer.cursor(raw['cursors'][index - 1])} if kind == 'orders' else kept))
            files[kind].append(name)
    order_rows = [row for page in raw['orders'] for row in page]
    item_rows = [row for page in raw['catalog'] for row in page]
    _write(samples / 'manifest.json', {
        'tool': TOOL, 'provider': 'toss_place', 'created_at': _text(now), 'sample_merchant_ref': str(SAMPLE_MERCHANT),
        'window': {'from': window[0], 'to': window[1]}, 'page_size': args.page_size, 'api_version': version['version'], 'files': files})
    shapes = {'orders': shape_of(order_rows, 'order'), 'catalog': shape_of(item_rows, 'item')}
    return {
        'tool': TOOL, 'created_at': _text(now), 'mode': mode, 'window': {'from': window[0], 'to': window[1]}, 'api_version': version,
        'orders': _orders_section(merchant, mode, orders, order_rows),
        'catalog': _catalog_section(merchant, mode, catalog, item_rows),
        'differences': _differences(orders, catalog, shapes),
        'shape': shapes,
        'sample': {'directory': 'samples', 'files': ['manifest.json', 'merchant.json'] + files['orders'] + files['catalog'],
                   'dropped': dict(sanitizer.dropped), 'verdict_differences': differences},
        'raw': {'directory': 'raw', 'purged': args.purge_raw},
    }


def _server_verdict(check, envelope, merchant, mode):
    try:
        check(envelope, {'provider': 'toss_place', 'merchant_ref': merchant, 'mode': mode})
    except rules.RuleError as error:
        return error.code
    return 'ok'


def _orders_section(merchant, mode, envelope, rows):
    codes = {line['item_code'] for order in envelope['orders'] for line in order['lines'] if line['item_code'] is not None}
    return {'rows': len(rows), 'pages': len(envelope['pages']), 'accepted': len(envelope['orders']),
            'quarantined': len(envelope['quarantines']),
            'reasons': _count(diagnose_order(row) for row in rows),
            'readiness': _count(rules.readiness(order, codes) for order in envelope['orders']),
            'complete_window': envelope['complete_window'], 'reached_end': _reached_end(envelope),
            'server_rules': _server_verdict(rules.check_orders_envelope, envelope, merchant, mode)}


def _catalog_section(merchant, mode, envelope, rows):
    items = envelope['items']
    return {'rows': len(rows), 'pages': len(envelope['pages']), 'accepted': len(items), 'quarantined': len(envelope['quarantines']),
            'reasons': _count(diagnose_item(row) for row in rows),
            'with_code': sum(item['code'] is not None for item in items), 'without_code': sum(item['code'] is None for item in items),
            'with_barcode': sum(item['barcode'] is not None for item in items), 'complete': envelope['complete'],
            'reached_end': _reached_end(envelope),
            'server_rules': _server_verdict(rules.check_catalog_envelope, envelope, merchant, mode)}


def _reached_end(envelope):
    """Whether the last page read was the empty one that ends the list. A list longer than the page limit stops before it."""
    return bool(envelope['pages']) and envelope['pages'][-1]['terminal']


def _count(values):
    return dict(sorted(Counter(value for value in values if value is not None).items()))


def _differences(orders, catalog, shapes):
    lines = [line for order in orders['orders'] for line in order['lines']]
    with_options = [order for order in orders['orders']
                    if any(int(line['options_minor']) or line['option_codes'] for line in order['lines'])]
    matching = sum(order['lines_total_minor'] == order['charge']['list_minor'] for order in with_options)
    statuses = {}
    for prefix, kind, expected in (('', 'orders', EXPECTED_STATUSES), ('item.', 'catalog', EXPECTED_ITEM_STATUSES)):
        for path, observed in shapes[kind]['enums'].items():
            statuses[prefix + path] = {'observed': observed,
                                       'unexpected': sorted(value for value in observed if path in expected and value not in expected[path])}
    return {'option_amount': {'orders_with_options': len(with_options), 'list_price_matches_lines_total': matching,
                              'differs': len(with_options) - matching},
            'item_code': {'order_lines': len(lines), 'order_lines_without_code': sum(line['item_code'] is None for line in lines),
                          'catalog_items': len(catalog['items']), 'catalog_items_without_code': sum(i['code'] is None for i in catalog['items'])},
            'status_values': statuses}


def _answer(success):
    """The envelope the provider puts around every answer."""
    return {'resultType': 'SUCCESS', 'error': None, 'success': success}


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def _write_report(directory, report):
    _write(directory / 'report.json', report)
    (directory / 'report.md').write_text(_markdown(report), encoding='utf-8')


def _stopped_text(section, consequence):
    return '- 조회 범위를 끝까지 읽지 못했습니다(%d쪽에서 멈춤). %s' % (section['pages'], consequence)


def _markdown(report):
    orders, catalog, differences = report['orders'], report['catalog'], report['differences']
    option, code = differences['option_amount'], differences['item_code']
    lines = ['# 토스플레이스 표본 점검 결과', '', '이 파일에는 키, 이름, 전화번호, 카드 정보, 실제 주문 번호가 들어 있지 않습니다. 필드 이름과 상태 값만 원문 그대로입니다.', '',
             '## 조회', '', '- 방식: %s' % ('연습 실행(가상 매장)' if report['mode'] == 'mock_contract' else '읽기 전용 실제 조회'),
             '- 범위: %s ~ %s (한국 시간)' % (_kst(report['window']['from']), _kst(report['window']['to'])),
             '- API 버전: %s (어댑터 기준 %s)' % (report['api_version']['version'] or '확인하지 못함', report['api_version']['adapter_expects']),
             '', '## 주문', '', '- 읽은 주문 %d건(페이지 %d개), 어댑터가 받아들인 주문 %d건, 제외한 주문 %d건' % (
                 orders['rows'], orders['pages'], orders['accepted'], orders['quarantined']),
             '- 서버 규칙 점검: %s' % orders['server_rules']]
    lines += [] if orders['reached_end'] else [_stopped_text(orders, '이후 주문은 표본에 없습니다.')]
    lines += ['- 제외 사유: %s' % ', '.join('%s %d건' % item for item in orders['reasons'].items())] if orders['reasons'] else []
    lines += ['- 판매 주문으로 바꿀 수 있는지: ' + ', '.join('%s %d건' % (READINESS_TEXT.get(name, name), number)
                                                  for name, number in orders['readiness'].items())] if orders['readiness'] else []
    lines += ['', '## 상품', '', '- 읽은 상품 %d개, 받아들인 상품 %d개, 코드 있음 %d개, 코드 없음 %d개, 바코드 있음 %d개' % (
        catalog['rows'], catalog['accepted'], catalog['with_code'], catalog['without_code'], catalog['with_barcode']),
        '- 서버 규칙 점검: %s' % catalog['server_rules']]
    lines += [] if catalog['reached_end'] else [_stopped_text(catalog, '이후 상품은 표본에 없습니다.')]
    lines += ['- 제외 사유: %s' % ', '.join('%s %d건' % item for item in catalog['reasons'].items())] if catalog['reasons'] else []
    lines += ['', '## 어댑터의 가정과 실제의 차이', '',
              '1. 옵션 금액: 옵션이 있는 주문 %d건 중 상품 금액 합계와 정가(listPrice)가 맞는 주문 %d건, 다른 주문 %d건' % (
                  option['orders_with_options'], option['list_price_matches_lines_total'], option['differs']),
              '2. 상품 코드: 주문 줄 %d개 중 코드 없음 %d개, 상품 %d개 중 코드 없음 %d개' % (
                  code['order_lines'], code['order_lines_without_code'], code['catalog_items'], code['catalog_items_without_code'])]
    unexpected = {path: info['unexpected'] for path, info in differences['status_values'].items() if info['unexpected']}
    lines.append('3. 상태 값: ' + ('; '.join('%s에 %s' % (path, ', '.join(values)) for path, values in unexpected.items()) + '가 있습니다.'
                                  if unexpected else '어댑터가 아는 값만 있습니다.'))
    lines += ['', '## 어댑터가 읽지 않는 필드(경로, 형식, 등장 횟수)', '']
    for kind, title in (('orders', '주문'), ('catalog', '상품')):
        unread = [(path, info) for path, info in report['shape'][kind]['fields'].items() if not info['read']]
        lines.append('### %s' % title)
        lines += ['- `%s` %s %d회' % (path, '/'.join(info['types']), info['count']) for path, info in unread[:60]] or ['- 없음']
        lines += ['- (외 %d개)' % (len(unread) - 60)] if len(unread) > 60 else []
        missing = report['shape'][kind]['missing']
        lines += ['- 어댑터가 읽는데 없는 필드: ' + ', '.join('`%s` %d회' % item for item in missing.items())] if missing else []
        lines.append('')
    sample = report['sample']
    lines += ['## 표본', '', '- 파일 %d개: `samples/`' % len(sample['files']),
              '- 주문 번호, 결제 번호, 상품 번호, 상품명, 상품 코드, 카테고리명, 바코드는 `ORDER-0001`, `CODE-0001`, `TITLE-0001` 같은 이름으로 바꿨습니다.',
              '- 형식이 달라 복사하지 않은 값: %s' % (', '.join('`%s` %d개' % item for item in sample['dropped'].items()) or '없음'),
              '- 원본과 표본에 대한 어댑터 판정이 다른 행: %d개' % sample['verdict_differences'], '']
    return '\n'.join(lines)


# --- the safety net -------------------------------------------------------------------------------------------------------------

def _forbidden(merchant, access, secret, raw):
    """What must not be in anything handed over, in lower case and in the forms a JSON file writes it: the keys, the real store
    number, what the store's own response says about the store (its name, its business number) and the real identifiers.

    A shorter text would match by chance, so each kind has a shortest length. A number is compared as its digits."""
    candidates = [(access, 6), (secret, 6), (merchant, 8)]
    record = raw['merchant'] if isinstance(raw['merchant'], dict) else {}
    for value in record.values():
        if isinstance(value, str) and not re.fullmatch(r'[A-Z][A-Z_]{1,31}', value):   # a status such as ACTIVE is no secret
            candidates += [(value, 4), (re.sub(r'[^0-9]', '', value), 8)]
    for page in raw['orders']:
        for order in (row for row in page if isinstance(row, dict)):
            candidates.append((order.get('id'), 8))
            payments = order.get('payments')
            for payment in (row for row in payments if isinstance(row, dict)) if isinstance(payments, list) else ():
                candidates += [(payment.get('id'), 8), (payment.get('orderId'), 8)]
    for page in raw['catalog']:
        candidates += [(item.get('id'), 8) for item in page if isinstance(item, dict)]
    candidates += [(cursor, 8) for cursor in raw['cursors']]   # a cursor is made by the provider and can hold an identifier
    forbidden = set()
    for value, shortest in candidates:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value, shortest = str(value), 9
        if isinstance(value, str) and len(value) >= shortest and len(set(value)) > 1:   # '0000000000' is a placeholder, not a number
            forbidden.update(form.lower() for form in (value, json.dumps(value, ensure_ascii=False)[1:-1], json.dumps(value)[1:-1]))
    return forbidden


def _leaks(directory, forbidden):
    """The names of the files under ``directory`` that hold a forbidden text."""
    found = []
    for path in directory.rglob('*'):
        if path.is_file():
            text = path.read_text(encoding='utf-8').lower()
            if any(value in text for value in forbidden):
                found.append(path.name)
    return found


def _summarize(report, directory, say, purged):
    orders, catalog = report['orders'], report['catalog']
    say('완료했습니다.')
    say('  주문: 읽은 %d건 중 어댑터가 받아들인 주문 %d건, 제외한 주문 %d건' % (orders['rows'], orders['accepted'], orders['quarantined']))
    for reason, number in orders['reasons'].items():
        say('    제외 사유 %s: %d건' % (reason, number))
    for name, number in orders['readiness'].items():
        say('    %s: %d건' % (READINESS_TEXT.get(name, name), number))
    say('  상품: 읽은 %d개 중 받아들인 상품 %d개(코드 없음 %d개)' % (catalog['rows'], catalog['accepted'], catalog['without_code']))
    for name, section in (('주문', orders), ('상품', catalog)):
        if not section['reached_end']:
            say('  주의: %s을 끝까지 읽지 못했습니다(%d쪽에서 멈춤). 조회 범위를 줄이거나 --page-size를 늘려 다시 실행합니다.' % (name, section['pages']))
    say('  표본과 결과(넘겨도 되는 파일): %s' % directory)
    say('  원문(개인정보 포함, 넘기지 않음): %s' % ('이미 지웠습니다.' if purged else directory / 'raw'))
    if not purged:
        say('    확인이 끝나면 삭제합니다: Remove-Item -Recurse -Force "%s"' % (directory / 'raw'))
    say('다음: Claude에게 "표본 만들었어"라고 알려 주세요. 표본 폴더와 report.md만 읽으며 원문 폴더는 읽지 않습니다.')


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='replace')
    logging.disable(logging.CRITICAL)   # a library that logs a failed request would print the store number inside its URL
    try:
        raise SystemExit(run(sys.argv[1:] if argv is None else argv))
    except KeyboardInterrupt:
        print('중단했습니다. 만든 파일은 지웠습니다.')
        raise SystemExit(130) from None


if __name__ == '__main__':
    main()
