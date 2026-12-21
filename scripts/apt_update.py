"""아파트 원자료 갱신: 보관함(Release)에서 내려받고, API로 최근 N개월을 다시 받아 교체한 뒤 다시 올림. 금리·한국부동산원 지수도 갱신.

- 아파트 API가 아직 승인 전이거나 오류가 나면 경고만 남기고 기존 원자료를 그대로 씁니다(상업용 갱신·배포는 계속 진행).
- 환경변수: DATA_GO_KR_KEY(공공데이터포털), ECOS_KEY(한국은행 금리, 없으면 샘플키로 시도), REB_KEY(한국부동산원 R-ONE, 없으면 구별 지수 건너뜀),
  GH_TOKEN(Actions가 자동 제공),
  RT_NO_FETCH=1(API 호출 없이 내려받기만), RT_MONTHS(기본 3)
"""
import os, sys, glob, json, time, datetime, urllib.parse, urllib.request, tempfile, shutil, subprocess
import xml.etree.ElementTree as ET
import pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import *

KEY = os.environ.get('DATA_GO_KR_KEY', '').strip()
ECOS_KEY = os.environ.get('ECOS_KEY', '').strip() or 'sample'
REB_KEY = ''.join(ch for ch in os.environ.get('REB_KEY', '') if ch.isascii() and ch.isalnum())  # 붙여넣기 중 섞인 공백·줄바꿈 제거
MONTHS = int(os.environ.get('RT_MONTHS', '3'))
NO_FETCH = os.environ.get('RT_NO_FETCH') == '1'
URLS = {'trade': os.environ.get('RT_APT_TRADE_URL', 'https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev'),
        'rent': os.environ.get('RT_APT_RENT_URL', 'https://apis.data.go.kr/1613000/RTMSDataSvcAptRent/getRTMSDataSvcAptRent')}
SUMMARY = []


def warn(msg):
    for k in (KEY, REB_KEY):
        if k:
            msg = msg.replace(k, '***')
    print('::warning::' + msg)
    SUMMARY.append('- ⚠️ ' + msg)


def say(msg):
    print(msg)
    SUMMARY.append('- ' + msg)


# ---------- 보관함 ----------
def ensure_release():
    if gh('release', 'view', RELEASE, check=False).returncode == 0:
        return
    say(f'원자료 보관함({RELEASE})이 없어 처음으로 만듭니다 (초기 자료: {SEED_BRANCH} 브랜치)')
    subprocess.run(['git', 'fetch', '--depth=1', 'origin', SEED_BRANCH], cwd=ROOT, check=True)
    names = subprocess.run(['git', 'ls-tree', '--name-only', f'origin/{SEED_BRANCH}', 'seed/'], cwd=ROOT, check=True, text=True, capture_output=True).stdout.split()
    tmp = tempfile.mkdtemp()
    files = []
    for n in names:
        if n.endswith('.csv.gz'):
            out = os.path.join(tmp, os.path.basename(n))
            with open(out, 'wb') as f:
                subprocess.run(['git', 'show', f'origin/{SEED_BRANCH}:{n}'], cwd=ROOT, check=True, stdout=f)
            files.append(out)
    if not files:
        raise SystemExit('초기 원자료를 찾지 못했습니다.')
    gh('release', 'create', RELEASE, *files, '--prerelease', '--latest=false', '--title', '아파트 실거래 원자료 보관함',
       '--notes', '사이트 화면용이 아닌 원자료 보관함입니다. GitHub Actions가 매일 최근 3개월을 교체합니다. 직접 수정하지 마세요.')
    shutil.rmtree(tmp, ignore_errors=True)


def download():
    os.makedirs(RAW, exist_ok=True)
    gh('release', 'download', RELEASE, '-D', RAW, '--pattern', 'apt_*.csv.gz', '--clobber')
    n = len(glob.glob(os.path.join(RAW, 'apt_*.csv.gz')))
    say(f'원자료 파일 {n}개 내려받음')


def upload(files):
    if files:
        gh('release', 'upload', RELEASE, *files, '--clobber')
        say('보관함에 올림: ' + ', '.join(os.path.basename(f) for f in files))


# ---------- 공공데이터포털 ----------
def fetch(kind, lawd, ym, page):
    q = urllib.parse.urlencode({'serviceKey': KEY, 'LAWD_CD': lawd, 'DEAL_YMD': ym, 'numOfRows': 1000, 'pageNo': page})
    last = None
    for t in range(4):
        try:
            with urllib.request.urlopen(f'{URLS[kind]}?{q}', timeout=40) as r:
                return r.read().decode('utf-8')
        except Exception as e:
            last = e
            time.sleep(3 * (t + 1))
    raise last


def tx(it, *names):
    for n in names:
        v = it.findtext(n)
        if v is not None and v.strip() != '':
            return v.strip()
    return ''


def num(s, dec=0):
    s = (s or '').replace(',', '').strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return round(v, dec) if dec else int(round(v))


def parse_item(kind, it, gu):
    y, m, d = tx(it, 'dealYear'), tx(it, 'dealMonth').zfill(2), tx(it, 'dealDay').zfill(2)
    base = {'d': int(y + m + d) if y else None, 'gu': gu, 'dong': tx(it, 'umdNm'), 'jibun': tx(it, 'jibun'), 'name': tx(it, 'aptNm'),
            'area': num(tx(it, 'excluUseAr'), 4), 'floor': tx(it, 'floor'), 'built': tx(it, 'buildYear')}
    if kind == 'trade':
        base.update({'price': num(tx(it, 'dealAmount')), 'deal': tx(it, 'dealingGbn'), 'buyer': tx(it, 'buyerGbn'), 'seller': tx(it, 'slerGbn'),
                     'cancel': 'O' if tx(it, 'cdealType') == 'O' else '', 'cday': tx(it, 'cdealDay'), 'rgst': tx(it, 'rgstDate')})
    else:
        base.update({'dep': num(tx(it, 'deposit')), 'rent': num(tx(it, 'monthlyRent'), 1) or 0, 'ctype': tx(it, 'contractType'),
                     'rr': '사용' if tx(it, 'useRRRight') == '사용' else '', 'pdep': num(tx(it, 'preDeposit')), 'prent': num(tx(it, 'preMonthlyRent'), 1),
                     'term': tx(it, 'contractTerm')})
    return base


def fetch_window(kind, yms):
    rows, calls = [], 0
    for gu, code in SEOUL.items():
        cnt = 0
        for ym in yms:
            page = 1
            while True:
                text = fetch(kind, code, ym, page)
                try:
                    x = ET.fromstring(text)
                except ET.ParseError:
                    raise RuntimeError('응답을 읽지 못했습니다: ' + text[:200])
                auth = x.findtext('.//returnAuthMsg')
                if auth:
                    raise RuntimeError(f'인증 오류: {auth}')
                rc = x.findtext('.//resultCode')
                if rc and rc not in ('00', '000'):
                    raise RuntimeError(f'API 오류 [{rc}] {x.findtext(".//resultMsg")}')
                items = x.findall('.//item')
                if calls == 0 and items:
                    tags = {c.tag for c in items[0]}
                    need = {'dealYear', 'dealMonth', 'dealDay', 'umdNm', 'aptNm', 'excluUseAr'} | ({'dealAmount'} if kind == 'trade' else {'deposit', 'monthlyRent'})
                    if not need <= tags:
                        raise RuntimeError(f'응답 항목이 예상과 다릅니다. 없음: {sorted(need - tags)} / 받은 항목: {sorted(tags)}')
                for it in items:
                    rows.append(parse_item(kind, it, gu))
                    cnt += 1
                total = int(x.findtext('.//totalCount') or 0)
                calls += 1
                if page * 1000 >= total:
                    break
                page += 1
            time.sleep(0.15)
        print(f'  {kind} {gu:<6} {cnt:>6}건')
    df = pd.DataFrame(rows)
    df = df[df['d'].notna()]
    return df, calls


def update_kind(kind, yms):
    label = '매매' if kind == 'trade' else '전월세'
    try:
        fresh, calls = fetch_window(kind, yms)
    except Exception as e:
        warn(f'아파트 {label} API를 쓰지 못해 기존 원자료를 그대로 둡니다: {e}'
             + (' — 공공데이터포털에서 해당 API 활용신청(자동승인) 여부를 확인하세요.' if ('인증' in str(e) or 'SERVICE' in str(e).upper() or '403' in str(e) or '401' in str(e)) else ''))
        return []
    old = read_raw(kind)
    lo, hi = int(yms[0] + '00'), int(yms[-1] + '99')
    keep = old[(old['d'] < lo) | (old['d'] > hi)]
    replaced = len(old) - len(keep)
    if len(fresh) == 0 and replaced > 100:
        warn(f'아파트 {label}: 새로 받은 거래가 0건이라(기존 {replaced:,}건) 교체하지 않습니다.')
        return []
    cols = TRADE_COLS if kind == 'trade' else RENT_COLS
    for c in cols:
        if c not in fresh:
            fresh[c] = '' if c in STR_COLS else None
    allr = pd.concat([keep, fresh[cols]], ignore_index=True)
    changed = []
    for y in sorted({int(m[:4]) for m in yms}):
        changed.append(write_year(kind, y, allr[allr['d'] // 10000 == y]))
    say(f'아파트 {label} {yms[0]}~{yms[-1]}: 기존 {replaced:,}건 → 새 {len(fresh):,}건 (API {calls}회)')
    return changed


# ---------- 한국은행 ECOS ----------
def ecos(stat, cycle, a, b, item):
    """샘플키는 한 번에 10건까지라 나눠서 받음"""
    out = {}
    step = 1000 if ECOS_KEY != 'sample' else 10
    s = 1
    while True:
        url = f'https://ecos.bok.or.kr/api/StatisticSearch/{ECOS_KEY}/json/kr/{s}/{s + step - 1}/{stat}/{cycle}/{a}/{b}/{item}'
        with urllib.request.urlopen(url, timeout=30) as r:
            j = json.loads(r.read().decode('utf-8'))
        rows = j.get('StatisticSearch', {}).get('row', [])
        for row in rows:
            out[row['TIME']] = float(row['DATA_VALUE'])
        total = j.get('StatisticSearch', {}).get('list_total_count', 0)
        if not rows or s + step - 1 >= total:
            break
        s += step
        if ECOS_KEY == 'sample':  # 샘플키는 시작 위치를 옮겨도 앞 10건만 주므로 기간을 옮겨 받음
            break
    return out


def ecos_monthly(stat, item, start):
    out, a = {}, start
    end = now_kst().year * 100 + now_kst().month
    while a <= end:
        b = min(end, add_month(a, 9 if ECOS_KEY == 'sample' else 999))
        got = ecos(stat, 'M', str(a), str(b), item)
        out.update(got)
        a = add_month(b, 1)
    return out


# ---------- 한국부동산원 R-ONE (전국주택가격동향조사 월간 아파트 지수) ----------
REB_URL = 'https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do'
REB_TABLES = {'sale': 'A_2024_00045', 'jeonse': 'A_2024_00050'}  # (월) 매매가격지수_아파트, (월) 전세가격지수_아파트
REB_CLS = {'서울': '500008', '종로구': '530011', '중구': '530012', '용산구': '530013', '성동구': '530015', '광진구': '530016',
           '동대문구': '530017', '중랑구': '530018', '성북구': '530019', '강북구': '530020', '도봉구': '530021', '노원구': '530022',
           '은평구': '530024', '서대문구': '530025', '마포구': '530026', '양천구': '530029', '강서구': '530030', '구로구': '530031',
           '금천구': '530032', '영등포구': '530033', '동작구': '530034', '관악구': '530035', '서초구': '530037', '강남구': '530038',
           '송파구': '530039', '강동구': '530040'}


def reb_call(params, tries=10):
    """R-ONE 서버가 요청 일부를 응답 없이 끊는 경우가 잦아(약 절반) 짧은 간격으로 여러 번 다시 시도"""
    q = urllib.parse.urlencode({'KEY': REB_KEY, 'Type': 'json', **params})
    req = urllib.request.Request(REB_URL + '?' + q, headers={'User-Agent': 'Mozilla/5.0 (realtyboard dashboard)', 'Accept': 'application/json'})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.loads(r.read().decode('utf-8'))
            break
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(1 + i)
    blk = j.get('SttsApiTblData')
    if not blk:
        raise RuntimeError(json.dumps(j.get('RESULT', j), ensure_ascii=False)[:200])
    head = [h for b in blk for h in b.get('head', [])]
    total = next((h['list_total_count'] for h in head if 'list_total_count' in h), 0)
    return [x for b in blk for x in b.get('row', [])], total


def reb_table(table, start, end):
    """한 통계표의 전 지역 지수를 기간으로 받아 서울·25개 구만 추림 (페이지 단위 1,000행)"""
    names = {v: k for k, v in REB_CLS.items()}
    out, page, got = {}, 1, 0
    while True:
        rows, total = reb_call({'STATBL_ID': table, 'DTACYCLE_CD': 'MM', 'ITM_ID': '100001',
                                'START_WRTTIME': start, 'END_WRTTIME': end, 'pIndex': page, 'pSize': 1000})
        got += len(rows)
        for r in rows:
            name = names.get(str(r.get('CLS_ID')))
            if not name or r.get('DTA_VAL') in (None, ''):
                continue
            full = r.get('CLS_FULLNM', '')
            if not full.startswith('서울') or not (full == name or full.endswith('>' + name)):
                raise RuntimeError(f'{table} 지역 코드 불일치: {r.get("CLS_ID")} {full}')
            out.setdefault(name, {})[str(r['WRTTIME_IDTFR_ID'])] = round(float(r['DTA_VAL']), 3)
        if not rows or got >= total:
            break
        page += 1
        time.sleep(0.3)
    return out, page


def update_reb(m):
    """서울·25개 구 아파트 매매·전세가격지수. 처음엔 2019.01부터, 이후엔 최근 6개월만 다시 받아 덮어씀(수정 공표 반영).
    표 단위로 실패하면 그 표는 기존 값 유지."""
    if not REB_KEY:
        say('REB_KEY가 없어 한국부동산원 구별 지수는 건너뜁니다.')
        return False
    old = m.get('reb') or {}
    end = f'{now_kst():%Y%m}'
    cur = {k: {g: dict(v) for g, v in (old.get(k) or {}).items()} for k in REB_TABLES}
    changed = False
    got_full = {}
    for kind, table in REB_TABLES.items():
        have = cur[kind]
        full = len(have) < len(REB_CLS) or not have.get('서울') or old.get('from') != 'first'
        start = '199001' if full else str(add_month(int(max(have['서울'])), -6))   # 처음엔 제공되는 가장 이른 시점부터
        try:
            got, pages = reb_table(table, start, end)
            if set(got) != set(REB_CLS):
                raise RuntimeError(f'{kind}: 지역 {len(got)}/{len(REB_CLS)}개만 받음')
        except Exception as e:
            warn(f'한국부동산원 {kind} 지수 갱신 실패(기존 값 유지): {e}')
            continue
        for g, ser in got.items():
            for ym, v in ser.items():
                if have.setdefault(g, {}).get(ym) != v:
                    have[g][ym] = v
                    changed = True
        say(f'한국부동산원 {kind} 지수: {start}~ {pages}쪽 받음' + (f' (첫 시점 {min(have["서울"])})' if have.get('서울') else ''))
        if full:
            got_full[kind] = True
    if not cur['sale'].get('서울'):
        return False
    last = max(cur['sale']['서울'])
    base = old.get('base', '')
    for ym in sorted(cur['sale']['서울']):  # 모든 지역이 정확히 100인 달 = 기준시점(부동산원이 기준을 바꾸면 자동 반영)
        if all(abs(ser.get(ym, 0) - 100) < 1e-9 for ser in cur['sale'].values()):
            base = f'{ym[:4]}.{ym[4:]}=100'
    frm = 'first' if old.get('from') == 'first' or len(got_full) == len(REB_TABLES) else ''
    m['reb'] = {'base': base, 'last': last, 'sale': cur['sale'], 'jeonse': cur['jeonse'], 'from': frm}
    changed = changed or base != old.get('base')
    if changed:
        say(f'한국부동산원 구별 지수 갱신: {last[:4]}.{last[4:]}까지')
    return changed


# ---------- 한국부동산원 공동주택 실거래가격지수(아파트, 월) — 같은 집의 반복 거래로 만든 지수. 서울·5개 권역 ----------
REBTX_TABLES = {'sale': 'A_2024_00178', 'jeonse': 'A_2024_00182'}   # (월) 지역별 매매지수_아파트, (월) 지역별 전세지수_아파트
REBTX_REG = ['서울', '도심권', '동북권', '서북권', '서남권', '동남권']


def rebtx_table(table, start, end):
    out, page, got = {}, 1, 0
    while True:
        rows, total = reb_call({'STATBL_ID': table, 'DTACYCLE_CD': 'MM', 'START_WRTTIME': start, 'END_WRTTIME': end,
                                'pIndex': page, 'pSize': 1000})
        got += len(rows)
        for r in rows:
            full = str(r.get('CLS_FULLNM', ''))
            name = '서울' if full == '서울' else full[3:] if full.startswith('서울>') else None
            if name not in REBTX_REG or r.get('DTA_VAL') in (None, ''):
                continue
            out.setdefault(name, {})[str(r['WRTTIME_IDTFR_ID'])] = round(float(r['DTA_VAL']), 3)
        if not rows or got >= total:
            break
        page += 1
        time.sleep(0.3)
    return out


def update_rebtx(m):
    """처음엔 제공 첫 시점부터, 이후엔 최근 6개월만 다시 받아 덮어씀(수정 공표 반영). 실패하면 기존 값 유지"""
    if not REB_KEY:
        return False
    old = m.get('rebtx') or {}
    end = f'{now_kst():%Y%m}'
    cur = {k: {g: dict(v) for g, v in (old.get(k) or {}).items()} for k in REBTX_TABLES}
    changed = False
    for kind, table in REBTX_TABLES.items():
        have = cur[kind]
        full = not have.get('서울') or len(have) < len(REBTX_REG)
        start = '200001' if full else str(add_month(int(max(have['서울'])), -6))
        try:
            got = rebtx_table(table, start, end)
            if set(got) != set(REBTX_REG):
                raise RuntimeError(f'지역 {sorted(got)}만 받음')
        except Exception as e:
            warn(f'한국부동산원 실거래가격지수 {kind} 갱신 실패(기존 값 유지): {e}')
            continue
        for g, ser in got.items():
            for ym, v in ser.items():
                if have.setdefault(g, {}).get(ym) != v:
                    have[g][ym] = v
                    changed = True
        say(f'한국부동산원 실거래가격지수 {kind}: {start}~ (첫 시점 {min(have["서울"])}, 마지막 {max(have["서울"])})')
    if not cur['sale'].get('서울'):
        return False
    base = old.get('base', '')
    for ym in sorted(cur['sale']['서울']):
        if all(abs(ser.get(ym, 0) - 100) < 1e-9 for ser in cur['sale'].values()):
            base = f'{ym[:4]}.{ym[4:]}=100'
    m['rebtx'] = {'base': base, 'last': max(cur['sale']['서울']), 'sale': cur['sale'], 'jeonse': cur['jeonse']}
    return changed or base != old.get('base')


HIST_FROM = 200601   # 아파트 실거래 시작 월 — 금리도 이때부터 그래프에 그림


def backfill_rates(m):
    """주담대 금리(월)와 기준금리 결정 이력을 HIST_FROM부터 채움(이미 있으면 건너뜀)"""
    changed = False
    try:
        if min(int(k) for k in m['mort']) > HIST_FROM:
            got = ecos_monthly('121Y006', 'BECBLA0302', HIST_FROM)
            add = {k: v for k, v in got.items() if k not in m['mort']}
            if add:
                m['mort'].update(add); m['mort'] = dict(sorted(m['mort'].items())); changed = True
                say(f'주담대 금리 과거분 {len(add)}개월 채움({min(add)}~)')
    except Exception as e:
        warn(f'주담대 금리 과거분 채우기 실패(기존 값 유지): {e}')
    try:
        first = m['rate'][0][0]
        want = f'{HIST_FROM // 100}-{HIST_FROM % 100:02d}-01'
        if first > want:
            a, b = f'{HIST_FROM // 100 - 1}0101', first.replace('-', '')
            got = {}
            d = datetime.date(int(a[:4]), 1, 1)
            while d.strftime('%Y%m%d') < b:   # 일별 값을 반년씩(샘플키는 10건 한도라 실제 키 필요)
                e = min(d + datetime.timedelta(days=180), datetime.date(int(b[:4]), int(b[4:6]), int(b[6:])))
                got.update(ecos('722Y001', 'D', d.strftime('%Y%m%d'), e.strftime('%Y%m%d'), '0101000'))
                d = e + datetime.timedelta(days=1)
            pts, prev = [], None
            for k in sorted(got):
                if k >= b:
                    break
                if prev is None or abs(got[k] - prev) > 1e-9:
                    pts.append([f'{k[:4]}-{k[4:6]}-{k[6:]}', got[k]]); prev = got[k]
            keep = [p for p in pts if p[0] >= want]
            before = [p for p in pts if p[0] < want]
            if before and (not keep or keep[0][0] > want):
                keep.insert(0, before[-1])   # 시작 시점에 적용 중이던 금리
            if keep and abs(keep[-1][1] - m['rate'][0][1]) < 1e-9 and keep[-1][0] < first:
                pass
            if keep:
                m['rate'] = keep + [p for p in m['rate'] if p[0] > keep[-1][0]]
                changed = True
                say(f'기준금리 과거 결정 {len(keep)}개 채움({keep[0][0]}~)')
    except Exception as e:
        warn(f'기준금리 과거분 채우기 실패(기존 값 유지): {e}')
    return changed


def update_macro():
    m = load_macro()
    changed = backfill_rates(m)
    for key, stat, item in [('mort', '121Y006', 'BECBLA0302')]:
        try:
            last = max(int(k) for k in m[key])
            got = ecos_monthly(stat, item, add_month(last, -3))
            for k, v in got.items():
                if m[key].get(k) != v:
                    m[key][k] = v
                    changed = True
        except Exception as e:
            warn(f'ECOS {key} 갱신 실패(기존 값 유지): {e}')
    try:  # 기준금리: 최근 일별 값이 마지막 결정값과 다르면 추가
        t = now_kst()
        a = (t - datetime.timedelta(days=9 if ECOS_KEY == 'sample' else 30)).strftime('%Y%m%d')
        got = ecos('722Y001', 'D', a, t.strftime('%Y%m%d'), '0101000')
        if got:
            d, v = max(got.items())
            if abs(v - m['rate'][-1][1]) > 1e-9:
                first = min(k for k, x in got.items() if abs(x - v) < 1e-9)
                m['rate'].append([f'{first[:4]}-{first[4:6]}-{first[6:]}', v])
                changed = True
                say(f'기준금리 변경 반영: {v:.2f}%')
    except Exception as e:
        warn(f'ECOS 기준금리 확인 실패(기존 값 유지): {e}')
    changed = update_reb(m) or changed
    changed = update_rebtx(m) or changed
    if changed:
        m['updated'] = now_kst().strftime('%Y-%m-%d')
        save_macro(m)
        say('금리·지수 자료 갱신됨')


def main():
    ensure_release()
    download()
    if NO_FETCH:
        say('API 호출 없이 기존 원자료로 화면만 다시 만듭니다.')
        return
    t = now_kst()
    yms, y, mo = [], t.year, t.month
    for _ in range(MONTHS):
        yms.append(f'{y}{mo:02d}')
        y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
    yms.reverse()
    if KEY:
        files = update_kind('trade', yms) + update_kind('rent', yms)
        upload(files)
    else:
        warn('DATA_GO_KR_KEY가 없어 아파트 API 갱신을 건너뜁니다.')
    update_macro()


if __name__ == '__main__':
    try:
        main()
    finally:
        s = os.environ.get('GITHUB_STEP_SUMMARY')
        if s and SUMMARY:
            with open(s, 'a', encoding='utf-8') as f:
                f.write(f'### 아파트 실거래 {now_kst():%Y-%m-%d %H:%M} KST\n' + '\n'.join(SUMMARY) + '\n')
