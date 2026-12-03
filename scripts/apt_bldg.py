"""단지 기본정보(건축물대장, 국토교통부 건축HUB) 수집 — 하루 호출 한도 안에서 조금씩 채움

- 대상: 실거래 원자료(raw_apt)에 나오는 모든 단지(구|법정동|지번)
- 기본정보(단지당 2~3회 호출): 총괄표제부(세대수·동수·사용승인일·주차·용적률), 표제부(동별 층수·세대수)
- 타입별 세대수(호수 × 약 10줄 → 단지당 수십~수백 회): 전유공용면적에서 전유 면적을 호별로 합산해 전용면적 정수 단위로 셈
- 순서: 기본정보 먼저(고가 단지 → 최근 거래 많은 순), 그다음 타입별 세대수(같은 순서)
- 결과: data/bldg.json (저장소에 보관), data/bjd.json (법정동 코드)
- 환경변수: DATA_GO_KR_KEY, BLDG_BUDGET(1회 최대 호출, 기본 8000), BLDG_MINUTES(최대 실행 분, 기본 90)
"""
import os, sys, json, time, math, re, threading, urllib.request, urllib.parse, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import *

KEY = os.environ.get('DATA_GO_KR_KEY', '').strip()
BUDGET = int(os.environ.get('BLDG_BUDGET', '8000'))
MINUTES = float(os.environ.get('BLDG_MINUTES', '90'))
HUB = 'https://apis.data.go.kr/1613000/BldRgstHubService/'
TRADE = 'https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev'
BLDG = os.path.join(ROOT, 'data', 'bldg.json')
BJD = os.path.join(ROOT, 'data', 'bjd.json')
REFRESH_BASIC, REFRESH_TYPES, RETRY_NONE = 180, 365, 60   # 다시 확인 주기(일)
T0 = time.time()
CALLS = {'hub': 0, 'trade': 0}
LAT = []          # 건축HUB 응답 시간(초)
LOCK = threading.Lock()
STOP = {'why': ''}
WORKERS = int(os.environ.get('BLDG_WORKERS', '6'))


class Stop(Exception):
    pass


def warn(msg):
    print('::warning::' + msg.replace(KEY, '***') if KEY else msg, flush=True)


def today():
    return now_kst().strftime('%Y%m%d')


def age(d):
    if not d:
        return 1e9
    a = datetime.datetime.strptime(d, '%Y%m%d'); b = datetime.datetime.strptime(today(), '%Y%m%d')
    return (b - a).days


def left():
    if STOP['why']:
        raise Stop(STOP['why'])
    if CALLS['hub'] >= BUDGET or time.time() - T0 > MINUTES * 60:
        raise Stop('예산·시간 소진')


def http(url, params, tries=3):
    q = urllib.parse.urlencode({'serviceKey': KEY, **params})
    for i in range(tries):
        try:
            with urllib.request.urlopen(url + '?' + q, timeout=30) as r:
                txt = r.read().decode('utf-8', 'replace')
            if not txt.strip():
                raise RuntimeError('빈 응답')
            return txt
        except Exception as e:
            if i == tries - 1:
                raise RuntimeError((str(e) or type(e).__name__).replace(KEY, '***'))
            time.sleep(3 * (i + 1))


def hub(op, base, page=1):
    left()
    with LOCK:
        CALLS['hub'] += 1
    t = time.time()
    txt = http(HUB + op, {**base, 'numOfRows': 100, 'pageNo': page, '_type': 'json'})
    LAT.append(time.time() - t)
    if 'LIMITED' in txt or 'EXCEEDS' in txt:
        STOP['why'] = '호출 한도 초과'
        raise Stop('호출 한도 초과')
    try:
        j = json.loads(txt)
    except Exception:
        if 'SERVICE_KEY' in txt or 'NOT_REGISTERED' in txt or 'Unauthorized' in txt:
            STOP['why'] = '건축HUB 인증 실패(활용신청 확인 필요)'
            raise Stop(STOP['why'])
        raise RuntimeError(txt[:200])
    body = j.get('response', {}).get('body', {})
    rc = j.get('response', {}).get('header', {}).get('resultCode')
    if rc not in (None, '00'):
        raise RuntimeError(f'{op} [{rc}] ' + str(j.get('response', {}).get('header', {}).get('resultMsg')))
    items = (body.get('items') or {}).get('item') or [] if isinstance(body.get('items'), dict) else []
    items = items if isinstance(items, list) else [items]
    return items, int(body.get('totalCount') or 0)


def hub_all(op, base, max_pages=None):
    items, total = hub(op, base, 1)
    pages = math.ceil(total / 100)
    if max_pages and pages > max_pages:
        raise RuntimeError(f'{op} {pages}쪽 (예산 초과)')
    if CALLS['hub'] + pages - 1 > BUDGET:
        raise Stop(f'남은 호출로 {pages}쪽 단지를 끝낼 수 없어 다음 실행으로 넘김')
    for p in range(2, pages + 1):
        it, _ = hub(op, base, p)
        items += it
    return items, total


# ---------- 법정동 코드 (실거래 API 응답의 sggCd+umdCd) ----------
def ensure_bjd(need, months_per_run=6):
    """need: {구: set(법정동)} → data/bjd.json 갱신. 법정동 코드는 실거래 API 응답(sggCd+umdCd)에서 얻는데,
    최근 거래가 없는 동은 과거 달까지 거슬러 봐야 해서 실행마다 구별로 몇 달씩만 더 거슬러 확인(진행 위치는 _scan에 저장)."""
    bjd = json.load(open(BJD, encoding='utf-8')) if os.path.exists(BJD) else {}
    scan = bjd.pop('_scan', {})
    cur = int(now_kst().strftime('%Y%m'))
    for gu, dongs in need.items():
        if not {d for d in dongs if f'{gu}|{d}' not in bjd}:
            continue
        ym = add_month(int(scan[gu]), -1) if gu in scan else cur
        for _ in range(months_per_run):
            if ym < 201901 or time.time() - T0 > MINUTES * 60 / 3:
                break
            CALLS['trade'] += 1
            try:
                x = ET.fromstring(http(TRADE, {'LAWD_CD': SEOUL[gu], 'DEAL_YMD': ym, 'numOfRows': 1000, 'pageNo': 1}))
            except Exception as e:
                warn(f'법정동 코드 확인 실패 {gu} {ym}: {e}'); break
            for it in x.iter('item'):
                d = (it.findtext('umdNm') or '').strip(); sg = (it.findtext('sggCd') or '').strip(); u = (it.findtext('umdCd') or '').strip()
                if d and sg and u:
                    bjd[f'{gu}|{d}'] = sg + u
            scan[gu] = ym
            if not {d for d in dongs if f'{gu}|{d}' not in bjd}:
                break
            ym = add_month(ym, -1)
    out = dict(sorted(bjd.items())); out['_scan'] = scan
    with open(BJD, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=0)
    miss = sum(1 for g, ds in need.items() for d in ds if f'{g}|{d}' not in bjd)
    if miss:
        print(f'법정동 코드 아직 못 찾은 동 {miss}곳 — 다음 실행에서 더 거슬러 확인', flush=True)
    return bjd


def parse_jibun(j):
    j = str(j or '').strip()
    m = re.fullmatch(r'(산\s*)?(\d+)(?:-(\d+))?', j)
    if not m:
        return None
    return {'platGbCd': '1' if m.group(1) else '0', 'bun': f'{int(m.group(2)):04d}', 'ji': f'{int(m.group(3) or 0):04d}'}


def is_apt(it):
    return str(it.get('mainPurpsCd', '')).startswith('0200') or '아파트' in str(it.get('etcPurps', '')) or '공동주택' in str(it.get('mainPurpsCdNm', ''))


def fetch_basic(base):
    recap, _ = hub('getBrRecapTitleInfo', base)
    titles, _ = hub_all('getBrTitleInfo', base, max_pages=5)
    main = [t for t in titles if str(t.get('mainAtchGbCd')) == '0']
    apt = [t for t in main if is_apt(t)] or main
    r = max(recap, key=lambda x: x.get('hhldCnt') or 0) if recap else None
    if not r and not apt:
        return None
    use = (r or {}).get('useAprDay') or max((t.get('useAprDay') or '' for t in apt), default='')
    o = {'nm': str((r or (apt[0] if apt else {})).get('bldNm') or '').strip(),
         'u': str(use).strip()[:8],
         'h': int((r or {}).get('hhldCnt') or sum(int(t.get('hhldCnt') or 0) for t in apt)),
         'dc': int((r or {}).get('mainBldCnt') or len(apt)),
         'fl': max((int(t.get('grndFlrCnt') or 0) for t in apt), default=0),
         'pk': int((r or {}).get('totPkngCnt') or 0),
         'vr': round(float((r or {}).get('vlRat') or 0), 1)}
    return o


def fetch_types(base):
    items, total = hub_all('getBrExposPubuseAreaInfo', base)
    ho = {}
    for it in items:
        if str(it.get('exposPubuseGbCd')) != '1' or not is_apt(it):
            continue
        k = (str(it.get('dongNm') or '').strip(), str(it.get('hoNm') or '').strip())
        ho[k] = ho.get(k, 0) + float(it.get('area') or 0)
    ty = {}
    for a in ho.values():
        if a <= 0:
            continue
        py = int(math.floor(a)); c = ty.setdefault(str(py), [0, a, a])
        c[0] += 1; c[1] = min(c[1], a); c[2] = max(c[2], a)
    return {k: [v[0], round(v[1], 2), round(v[2], 2)] for k, v in sorted(ty.items(), key=lambda x: int(x[0]))}, total


def lots_by_priority():
    import pandas as pd
    s = read_raw('trade'); r = read_raw('rent')
    s = s[s['cancel'] != 'O']
    for df in (s, r):
        df['lot'] = df['gu'] + '|' + df['dong'] + '|' + df['jibun'].astype(str)
    s['p'] = pd.to_numeric(s['price'], errors='coerce')
    mx = s.groupby('lot')['p'].max()
    recent = s[s['d'] >= int(f'{add_month(int(now_kst().strftime("%Y%m")), -24)}01')].groupby('lot').size()
    lots = sorted(set(s['lot']) | set(r['lot']), key=lambda k: (-int(recent.get(k, 0)), k))
    lux = [k for k in lots if (mx.get(k, 0) or 0) >= 200000]
    return lux, [k for k in lots if k not in set(lux)]


def main():
    if not KEY:
        print('DATA_GO_KR_KEY 없음 — 건너뜀'); return
    os.makedirs(RAW, exist_ok=True)
    if not glob.glob(os.path.join(RAW, 'apt_trade_*.csv.gz')):
        gh('release', 'download', RELEASE, '-D', RAW, '--pattern', 'apt_*.csv.gz', '--clobber')
    lux, rest = lots_by_priority(); lots = lux + rest
    B = json.load(open(BLDG, encoding='utf-8')) if os.path.exists(BLDG) else {}
    need = {}
    for k in lots:
        g, d, _ = k.split('|', 2); need.setdefault(g, set()).add(d)
    bjd = ensure_bjd(need)
    done = {'basic': 0, 'types': 0, 'none': 0, 'err': 0}

    def work(phase, k):
        if STOP['why']:
            return
        g, d, j = k.split('|', 2)
        rec = dict(B.get(k, {}))
        code = bjd.get(f'{g}|{d}'); pj = parse_jibun(j)
        if not code or not pj:
            return
        base = {'sigunguCd': code[:5], 'bjdongCd': code[5:], **pj}
        try:
            if phase == 'basic':
                if rec.get('s') == 'n' and age(rec.get('t')) < RETRY_NONE:
                    return
                if rec.get('s') == 'y' and age(rec.get('t')) < REFRESH_BASIC:
                    return
                o = fetch_basic(base)
                if o:
                    rec.update(o); rec['s'] = 'y'; key = 'basic'
                else:
                    rec['s'] = 'n'; key = 'none'
                rec['t'] = today()
            else:
                if rec.get('s') != 'y' or age(rec.get('tt')) < REFRESH_TYPES:
                    return
                ty, total = fetch_types(base)
                rec['ty'] = ty; rec['tt'] = today(); key = 'types'
            with LOCK:
                B[k] = rec; done[key] += 1
        except Stop as e:
            STOP['why'] = STOP['why'] or str(e)
        except Exception as e:
            with LOCK:
                done['err'] += 1; n = done['err']
            if n <= 20:
                warn(f'{k}: {e}')

    for phase, group in (('basic', lux), ('types', lux), ('basic', rest), ('types', rest)):
        if STOP['why']:
            break
        with ThreadPoolExecutor(WORKERS) as ex:
            list(ex.map(lambda k: work(phase, k), group))
    stop = STOP['why']
    with open(BLDG, 'w', encoding='utf-8') as f:
        json.dump(dict(sorted(B.items())), f, ensure_ascii=False, separators=(',', ':'))
    have = sum(1 for v in B.values() if v.get('s') == 'y'); havet = sum(1 for v in B.values() if 'ty' in v)
    msg = (f'건축물대장: 이번 실행 기본정보 {done["basic"]:,} · 타입별 {done["types"]:,} · 대장 없음 {done["none"]:,} · 오류 {done["err"]:,}'
           f' (호출 {CALLS["hub"]:,}회, 응답 중앙 {sorted(LAT)[len(LAT)//2] if LAT else 0:.1f}초·동시 {WORKERS}, 법정동 확인 {CALLS["trade"]:,}회){" · 중단: " + stop if stop else ""}'
           f' / 누적 기본정보 {have:,}/{len(lots):,} · 타입별 {havet:,}')
    print(msg, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')
    if stop.startswith('건축HUB 인증'):
        warn(stop)


if __name__ == '__main__':
    main()
