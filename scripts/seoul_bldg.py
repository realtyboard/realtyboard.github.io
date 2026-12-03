"""단지 기본정보 — 서울 열린데이터광장 건축물대장(총괄표제부·표제부) 전체를 받아 단지별로 정리

- 총괄표제부(aiVBigDjrRecapTitle, 약 2만 건)와 표제부(vBigDjrTitle, 약 58만 건)를 1,000건씩 동시에 받음(수 분)
- 단지 = 실거래 원자료의 구|법정동|지번. 대장의 대지위치(시군구·법정동·주지번-부지번)로 연결
- 결과: data/bldg.json 의 기본정보 갱신(사용승인일 u, 세대수 h, 동수 dc, 최고층 fl, 주차 pk, 용적률 vr). 타입별 세대수(ty)는 건드리지 않음
- 환경변수: SEOUL_KEY(서울 열린데이터광장 인증키), SEOUL_WORKERS(동시 요청, 기본 8)
"""
import os, sys, json, time, math, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import *

SKEY = os.environ.get('SEOUL_KEY', '').strip()
WORKERS = int(os.environ.get('SEOUL_WORKERS', '8'))
BLDG = os.path.join(ROOT, 'data', 'bldg.json')
API = 'http://openapi.seoul.go.kr:8088/{key}/json/{svc}/{a}/{b}/'


def warn(msg):
    print('::warning::' + (msg.replace(SKEY, '***') if SKEY else msg), flush=True)


def page(svc, a, b, tries=4, timeout=120):
    for i in range(tries):
        try:
            with urllib.request.urlopen(API.format(key=SKEY, svc=svc, a=a, b=b), timeout=timeout) as r:
                j = json.loads(r.read().decode('utf-8'))
            blk = j.get(svc)
            if not blk:
                res = j.get('RESULT', {})
                if res.get('CODE') == 'INFO-200':      # 해당 범위 자료 없음
                    return [], 0
                raise RuntimeError(f"{res.get('CODE')} {res.get('MESSAGE')}")
            return blk.get('row', []), int(blk.get('list_total_count') or 0)
        except Exception as e:
            if i == tries - 1:
                raise RuntimeError(f'{svc} {a}-{b}: ' + str(e).replace(SKEY, '***'))
            time.sleep(3 * (i + 1))


def scan(svc, keep, workers=WORKERS):
    """서비스 전체를 1,000건씩 받아 keep(row)가 돌려준 값만 모음"""
    first, total = page(svc, 1, 1000)
    out = [x for x in map(keep, first) if x]
    starts = list(range(1001, total + 1, 1000))
    def one(a):
        rows, _ = page(svc, a, min(a + 999, total))
        return [x for x in map(keep, rows) if x]
    with ThreadPoolExecutor(workers) as ex:
        for part in ex.map(one, starts):
            out += part
    return out, total, len(starts) + 1


def lotkey(r):
    gu = str(r.get('SGG_CD_NM') or '').replace('서울특별시', '').strip()
    dong = str(r.get('STDG_CD_NM') or '').strip()
    try:
        m = int(str(r.get('MN_LOTNO') or '').strip()); s = int(str(r.get('SUB_LOTNO') or '0').strip() or 0)
    except ValueError:
        return None
    if not gu or not dong or m <= 0:
        return None
    j = f'{m}-{s}' if s else f'{m}'
    if str(r.get('PLOT_SE_CD_NM') or '').strip() == '산':
        j = '산' + j
    return f'{gu}|{dong}|{j}'


def ymd(v):
    d = ''.join(ch for ch in str(v or '') if ch.isdigit())[:8]
    return d if len(d) == 8 and d[:4] > '1900' else ''


def num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def is_apt(r):
    return '아파트' in str(r.get('ETC_USG_CN') or '') or '아파트' in str(r.get('MN_USG_CD_NM') or '') or str(r.get('MN_USG_CD_NM') or '') == '공동주택'


def our_lots():
    os.makedirs(RAW, exist_ok=True)
    if not glob.glob(os.path.join(RAW, 'apt_trade_*.csv.gz')):
        gh('release', 'download', RELEASE, '-D', RAW, '--pattern', 'apt_*.csv.gz', '--clobber')
    lots = set()
    for kind in ('trade', 'rent'):
        df = read_raw(kind)
        lots |= set(df['gu'] + '|' + df['dong'] + '|' + df['jibun'].astype(str))
    return lots


def main():
    if not SKEY:
        print('SEOUL_KEY 없음 — 건너뜀'); return
    t0 = time.time()
    lots = our_lots()

    def k_recap(r):
        k = lotkey(r)
        if k not in lots:
            return None
        return (k, {'u': ymd(r.get('USE_APRV_YMD')), 'h': int(num(r.get('HH_CNT'))), 'dc': int(num(r.get('MBLD_CNT'))),
                    'pk': int(num(r.get('TPKCT_CNT'))), 'vr': round(num(r.get('FART')), 1), 'apt': is_apt(r)})

    def k_title(r):
        k = lotkey(r)
        if k not in lots or str(r.get('MANX_SE_CD_NM') or '').strip() != '주건축물':
            return None
        pk = sum(num(r.get(c)) for c in ('INDR_MCNCL_CNTOM', 'OTDR_MCNCL_CNTOM', 'INDR_SFPRPL_CNTOM', 'OTDR_SFPRPL_CNTOM'))
        try:
            fl = int(num(r.get('GRND_NOFL')))
        except ValueError:
            fl = 0
        return (k, {'u': ymd(r.get('USE_APRV_YMD')), 'h': int(num(r.get('HH_CNT'))), 'fl': fl, 'pk': int(pk),
                    'vr': round(num(r.get('FART')), 1), 'apt': is_apt(r)})

    recap, n1, p1 = scan('aiVBigDjrRecapTitle', k_recap)
    title, n2, p2 = scan('vBigDjrTitle', k_title)
    R = {}
    for k, o in recap:   # 단지당 아파트 용도·세대수 큰 총괄표제부 하나
        if k not in R or (o['apt'], o['h']) > (R[k]['apt'], R[k]['h']):
            R[k] = o
    T = {}
    for k, o in title:
        T.setdefault(k, []).append(o)

    B = json.load(open(BLDG, encoding='utf-8')) if os.path.exists(BLDG) else {}
    today = now_kst().strftime('%Y%m%d')
    got = 0
    for k in lots:
        r = R.get(k); ts = T.get(k, [])
        apt = [t for t in ts if t['apt']] or ts
        if not r and not apt:
            continue
        o = {'u': (r or {}).get('u') or max((t['u'] for t in apt), default=''),
             'h': (r or {}).get('h') or sum(t['h'] for t in apt),
             'dc': (r or {}).get('dc') or len(apt),
             'fl': max((t['fl'] for t in apt), default=0),
             'pk': (r or {}).get('pk') or sum(t['pk'] for t in apt),
             'vr': (r or {}).get('vr') or (apt[0]['vr'] if len(apt) == 1 else 0)}
        rec = B.get(k, {})
        rec.update(o); rec['s'] = 'y'; rec['t'] = today; rec['src'] = 'seoul'
        B[k] = rec; got += 1
    with open(BLDG, 'w', encoding='utf-8') as f:
        json.dump(dict(sorted(B.items())), f, ensure_ascii=False, separators=(',', ':'))
    msg = (f'서울시 건축물대장 기본정보: 단지 {got:,}/{len(lots):,}곳 연결 (총괄표제부 {n1:,}건·{p1}회, 표제부 {n2:,}건·{p2}회, '
           f'{(time.time() - t0) / 60:.1f}분)')
    print(msg, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')


if __name__ == '__main__':
    main()
