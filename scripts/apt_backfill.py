"""아파트 실거래 과거 자료(2018년 이전) 이어받기 — 화면에는 아직 쓰지 않는 작업용 수집

- 매매 2006-01~2018-12, 전월세 BF_RENT_FROM(기본 2011-01)~2018-12, 서울 25개 구, 국토부 실거래 API(DATA_GO_KR_KEY)
- 한 달(25개 구 전체)을 다 받으면 그 달 파일을 Release 'apt-backfill'에 올림(bf_{kind}_{YYYYMM}.csv.gz, 원자료와 같은 열)
  한 구라도 끝내 실패하면 그 달은 올리지 않고 다음 실행에서 다시 받음(빠진 채로 쓰지 않음)
- 하루 호출 한도에 걸리면 멈추고, 다음 날 정기 실행이 남은 달부터 이어받음
- 실행 시간이 다 되면 멈추고, 워크플로가 남은 달이 있으면 다시 실행
- BF_PROBE='trade:200512,200601;rent:201012,201101' 처럼 주면 종로구·강남구 해당 달 건수만 확인하고 끝냄(제공 시작 시점 확인용)
- BF_MERGE=1: 다 받은 월별 파일을 연도별 원자료(raw_apt/apt_{kind}_{YYYY}.csv.gz, 2019년 이후와 같은 형식)로 합침
  BF_PUBLISH=1이면 합친 연도 파일을 원자료 보관함(apt-data)에도 올림 — 이때부터 매일 갱신·화면에 반영됨
- 환경변수: DATA_GO_KR_KEY, GH_TOKEN, BF_MINUTES(기본 320), BF_WORKERS(기본 5), BF_RENT_FROM(YYYYMM)
"""
import os, sys, time, gzip, threading, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import ROOT, SEOUL, TRADE_COLS, RENT_COLS, STR_COLS, add_month, gh
import apt_update as AU

TAG = 'apt-backfill'
KEY = AU.KEY
MINUTES = float(os.environ.get('BF_MINUTES', '320'))
WORKERS = int(os.environ.get('BF_WORKERS', '5'))
RANGE = {'trade': (200601, 201812), 'rent': (int(os.environ.get('BF_RENT_FROM') or '201101'), 201812)}
WORK = os.path.join(ROOT, 'bf_work')
T0 = time.time()
LOCK = threading.Lock()
STAT = {'calls': 0, 'retry': 0}


class Quota(Exception):
    pass


def say(m):
    print(m.replace(KEY, '***') if KEY else m, flush=True)


def call(kind, lawd, ym, page):
    """한 쪽 받기. 일시 오류는 다시 시도, 한도 초과는 Quota 예외"""
    q = urllib.parse.urlencode({'serviceKey': KEY, 'LAWD_CD': lawd, 'DEAL_YMD': ym, 'numOfRows': 1000, 'pageNo': page})
    last = None
    for t in range(5):
        try:
            with urllib.request.urlopen(f'{AU.URLS[kind]}?{q}', timeout=60) as r:
                text = r.read().decode('utf-8')
            with LOCK:
                STAT['calls'] += 1
            if 'LIMITED' in text.upper() and 'EXCEED' in text.upper():
                raise Quota(text[:200])
            x = ET.fromstring(text)
            auth = x.findtext('.//returnAuthMsg')
            if auth:
                if 'LIMIT' in auth.upper():
                    raise Quota(auth)
                raise RuntimeError(f'인증 오류: {auth}')
            rc = x.findtext('.//resultCode')
            if rc and rc not in ('00', '000'):
                if rc == '22':
                    raise Quota(x.findtext('.//resultMsg') or rc)
                raise RuntimeError(f'API 오류 [{rc}] {x.findtext(".//resultMsg")}')
            return x
        except Quota:
            raise
        except Exception as e:
            last = e
            with LOCK:
                STAT['retry'] += 1
            time.sleep(5 * (t + 1))
    raise RuntimeError(f'{kind} {lawd} {ym} {page}쪽: {last}')


def fetch_gu(kind, gu, ym):
    rows, page = [], 1
    while True:
        x = call(kind, SEOUL[gu], str(ym), page)
        rows += [AU.parse_item(kind, it, gu) for it in x.findall('.//item')]
        total = int(x.findtext('.//totalCount') or 0)
        if page * 1000 >= total:
            return rows, total
        page += 1


def fetch_month(kind, ym):
    with ThreadPoolExecutor(WORKERS) as ex:
        res = list(ex.map(lambda g: fetch_gu(kind, g, ym), SEOUL))
    rows = [r for rs, _ in res for r in rs]
    total = sum(t for _, t in res)
    if len(rows) != total:
        raise RuntimeError(f'{kind} {ym}: 받은 {len(rows)}건 ≠ 응답 총건수 {total}건')
    cols = TRADE_COLS if kind == 'trade' else RENT_COLS
    df = pd.DataFrame(rows, columns=cols)
    for c in cols:
        if c in STR_COLS:
            df[c] = df[c].fillna('').astype(str)
    return df[df['d'].notna()].sort_values('d')


def assets():
    r = gh('release', 'view', TAG, '--json', 'assets', '--jq', '.assets[].name', check=False)
    if r.returncode != 0:
        gh('release', 'create', TAG, '--prerelease', '--latest=false', '--title', '아파트 실거래 과거 자료(작업용)',
           '--notes', 'scripts/apt_backfill.py가 쓰는 작업용 월별 파일(2018년 이전). 화면 반영 전 단계.')
        return set()
    return set(r.stdout.split())


def months(a, b):
    out = []
    while a <= b:
        out.append(a); a = add_month(a, 1)
    return out


def probe(spec):
    for part in spec.split(';'):
        kind, yms = part.split(':')
        for ym in yms.split(','):
            for gu in ('종로구', '강남구'):
                try:
                    _, total = fetch_gu(kind, gu, int(ym))
                    say(f'확인 {kind} {ym} {gu}: {total:,}건')
                except Exception as e:
                    say(f'확인 {kind} {ym} {gu}: 실패 {e}')


def merge(publish=False):
    from apt_common import RAW, RELEASE, write_year
    have = assets()
    miss = [f'{k} {ym}' for k in RANGE for ym in months(*RANGE[k]) if f'bf_{k}_{ym}.csv.gz' not in have]
    if miss:
        raise SystemExit(f'아직 다 받지 못함: {len(miss)}개월 (예: {miss[:3]})')
    os.makedirs(WORK, exist_ok=True); os.makedirs(RAW, exist_ok=True)
    gh('release', 'download', TAG, '-D', WORK, '--pattern', 'bf_*.csv.gz', '--clobber')
    files = []
    for kind in RANGE:
        cols = TRADE_COLS if kind == 'trade' else RENT_COLS
        dt = {c: 'string' for c in cols if c in STR_COLS}
        for y in sorted({ym // 100 for ym in months(*RANGE[kind])}):
            parts = [pd.read_csv(os.path.join(WORK, f'bf_{kind}_{ym}.csv.gz'), dtype=dt, keep_default_na=False,
                                 na_values={c: [''] for c in cols if c not in STR_COLS}) for ym in months(*RANGE[kind]) if ym // 100 == y]
            df = pd.concat(parts, ignore_index=True)
            for c in cols:
                if c in STR_COLS:
                    df[c] = df[c].fillna('').astype(str)
            files.append(write_year(kind, y, df[cols]))
            say(f'{kind} {y}: {len(df):,}건')
    if publish:
        gh('release', 'upload', RELEASE, *files, '--clobber')
        say(f'원자료 보관함({RELEASE})에 {len(files)}개 연도 파일 올림')


def main():
    if os.environ.get('BF_MERGE') == '1':
        merge(os.environ.get('BF_PUBLISH') == '1'); return
    if not KEY:
        say('DATA_GO_KR_KEY 없음 — 건너뜀'); return
    if os.environ.get('BF_PROBE'):
        probe(os.environ['BF_PROBE']); return
    have = assets()
    todo = [(k, ym) for k in ('trade', 'rent') for ym in months(*RANGE[k]) if f'bf_{k}_{ym}.csv.gz' not in have]
    alln = sum(len(months(*RANGE[k])) for k in RANGE)
    say(f'과거 자료: 전체 {alln}개월(매매 {len(months(*RANGE["trade"]))} + 전월세 {len(months(*RANGE["rent"]))}), 남은 {len(todo)}개월')
    os.makedirs(WORK, exist_ok=True)
    done, quota, fails = 0, False, []
    for kind, ym in todo:
        if time.time() - T0 > MINUTES * 60:
            break
        t = time.time()
        try:
            df = fetch_month(kind, ym)
        except Quota as e:
            say(f'::warning::하루 호출 한도 도달 — 다음 실행에서 이어받음 ({e})'); quota = True; break
        except Exception as e:
            fails.append(ym); say(f'::warning::{kind} {ym} 실패(다음 실행에서 다시): {e}'); continue
        name = f'bf_{kind}_{ym}.csv.gz'; path = os.path.join(WORK, name)
        df.to_csv(path, index=False, compression={'method': 'gzip', 'compresslevel': 9, 'mtime': 0})
        gh('release', 'upload', TAG, path, '--clobber')
        os.remove(path); have.add(name); done += 1
        say(f'{kind} {ym}: {len(df):,}건 ({time.time() - t:.0f}초)')
    left = sum(1 for k in RANGE for ym in months(*RANGE[k]) if f'bf_{k}_{ym}.csv.gz' not in have)
    msg = (f'과거 자료 수집: 이번 실행 {done}개월, 남은 {left}/{alln}개월 (API {STAT["calls"]:,}회, 재시도 {STAT["retry"]:,}회'
           f'{", 한도 도달" if quota else ""}{", 실패 " + str(len(fails)) + "개월" if fails else ""})')
    say(msg)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'left={left}\ndone={done}\nquota={1 if quota else 0}\n')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')


if __name__ == '__main__':
    main()
