"""타입별 세대수 — 서울 열린데이터광장 건축물대장 전유공유면적표(vBigDjrExposPubuseArea, 약 2천만 줄) 전체를 이어받기로 수집

- 1,000줄씩 동시에 받아(기본 5개) 50쪽(5만 줄) 단위 블록으로 나눔. 블록마다 아파트 전유 부분만 골라
  [면적일련번호, 단지(구|법정동|지번), 대장일련번호(=호), 면적] 을 csv.gz로 GitHub Release 'bldg-expos'에 올림(e50_NNNN.csv.gz)
- 쪽 하나가 실패해도 바로 버리지 않음: 1차(재시도 1회, 10초 뒤)에서 실패한 쪽만 블록 끝에서 다시 받음(30·60초 뒤).
  그래도 빠진 쪽이 있으면 그 블록은 올리지 않고 다음 실행에서 다시 받음(빠진 채로 집계하지 않음)
- XML로 받음: JSON은 22자리 일련번호(면적일련번호·대장일련번호)를 실수로 바꿔 끝자리가 뭉개짐
  (예: 1000000000000025064851 → 1.0000000000000237E21) → 서로 다른 호가 한 호로 합쳐짐. XML은 원문 그대로
- XML이 아닌 응답은 본문 앞부분을 로그에 남김(원인 확인용, 인증키는 가림)
- 예전 200쪽 블록(expos_NNNN.csv.gz)도 그대로 씀: 예전 블록 b = 새 블록 4b~4b+3
- 실행 시간이 다 되면 멈추고, 다음 실행이 빠진 블록부터 이어서 받음
- 모든 블록이 모이면: 면적일련번호로 중복 제거 → 호(대장일련번호)별 전유면적 합 → 단지·전용면적 정수(㎡)별 세대수
  → data/bldg_types.json {단지: {평형: [세대수, 최소면적, 최대면적]}, '_meta': {...}}
- 다 모이면 호 단위 기준본 base.csv.gz(면적일련번호, 단지, 대장일련번호, 면적)를 Release에 남기고 블록은 지움
- 다 모은 뒤에는 전체를 다시 받지 않음(약 2천만 줄·수십 시간). 대신 매일 '변경분'만 받음:
  WORK_DTTM(작업일시) 조건으로 그날 바뀐 줄만 조회(하루 1~2만 줄 = 십여 번 호출, 1분 안팎)
  → 아파트 전유 줄을 Release의 delta.csv.gz(면적일련번호 기준 최신값)에 쌓음
  → 변경분이 닿은 단지만 '기준본 + 변경분(같은 면적일련번호는 변경분이 우선)'으로 다시 셈
  (기준본이 없으면 전체 집계본에 없던 단지만 변경분으로 만듦)
  진행 상태: data/bldg_types_inc.json {until: 마지막으로 받은 날, rows: 쌓인 변경분 줄 수, lots: 다시 센 단지 수}
- 전체 다시 받기는 수동 실행(EXPOS_FULL=1)일 때만
- 환경변수: SEOUL_KEY, GH_TOKEN, EXPOS_MINUTES(최대 실행 분, 기본 320), EXPOS_WORKERS(기본 5), EXPOS_FULL(1이면 전체 다시 받기)
"""
import os, sys, csv, gzip, json, time, xml.etree.ElementTree as ET, math, shutil, datetime, subprocess, threading, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import ROOT, now_kst
import seoul_bldg as SB

SVC = 'vBigDjrExposPubuseArea'
TAG = 'bldg-expos'
BLOCK = 50                        # 쪽(1,000줄) 단위
OLD_BLOCK = 200                   # 예전 블록 크기(expos_NNNN)
MINUTES = float(os.environ.get('EXPOS_MINUTES', '320'))
WORKERS = int(os.environ.get('EXPOS_WORKERS', '5'))
OUT = os.path.join(ROOT, 'data', 'bldg_types.json')
WORK = os.path.join(ROOT, 'expos_work')
INC = os.path.join(ROOT, 'data', 'bldg_types_inc.json')
DELTA = 'delta.csv.gz'
BASE = 'base.csv.gz'
FULL = os.environ.get('EXPOS_FULL', '').strip() == '1'
T0 = time.time()
LOCK = threading.Lock()
STAT = {'pages': 0, 'retry_pages': 0, 'retry_ok': 0, 'nonjson': 0, 'timeout': 0, 'other': 0}


def say(m):
    print(m, flush=True)


def ghc(*a, check=True):
    return subprocess.run(['gh', *a], check=check, capture_output=True, text=True)


def assets():
    r = ghc('release', 'view', TAG, '--json', 'assets', '--jq', '.assets[].name', check=False)
    if r.returncode != 0:
        ghc('release', 'create', TAG, '--title', '건축물대장 전유공유면적 수집 블록(작업용)', '--notes',
            'scripts/seoul_expos.py가 쓰는 작업용 블록. 지워도 다음 실행이 처음부터 다시 받음.', '--prerelease', '--latest=false')
        return set()
    return set(x for x in r.stdout.split() if x.startswith(('expos_', 'e50_')))


def new_name(b):
    return f'e50_{b:04d}.csv.gz'


def covered(names):
    """올라가 있는 블록 이름 → 다 받은 새 블록 번호 집합(예전 200쪽 블록은 새 50쪽 블록 4개로 셈)"""
    out = set()
    for n in names:
        b = int(n.split('_')[1].split('.')[0])
        if n.startswith('expos_'):
            out |= {b * (OLD_BLOCK // BLOCK) + i for i in range(OLD_BLOCK // BLOCK)}
        else:
            out.add(b)
    return out


def keep(r):
    if str(r.get('EPCM_SE_CD_NM') or '').strip() != '전유':
        return None
    if '아파트' not in str(r.get('MN_USG_CD_NM') or '') and '아파트' not in str(r.get('ETC_USG_CN') or ''):
        return None
    k = SB.lotkey(r)
    a = SB.num(r.get('AREA'))
    if not k or a <= 0:
        return None
    return (str(r.get('EXPOS_CMAR_SN') or ''), k, str(r.get('BDRG_SN') or ''), round(a, 4))


def get_page(p, total, waits, day=None):
    """p쪽(1,000줄) 받기. waits = 실패 뒤 기다릴 초 목록(길이 = 재시도 횟수). day='YYYY-MM-DD'면 그날 바뀐 줄만"""
    a, b = p * 1000 + 1, min(p * 1000 + 1000, total)
    url = SB.API.format(key=SB.SKEY, svc=SVC, a=a, b=b).replace('/json/', '/xml/') + (urllib.parse.quote(day) + '/' if day else '')
    for i in range(len(waits) + 1):
        body = ''
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                body = r.read().decode('utf-8', 'replace')
            try:
                x = ET.fromstring(body)
            except ET.ParseError:
                with LOCK:
                    STAT['nonjson'] += 1; n = STAT['nonjson']
                if n <= 15:
                    head = ' '.join(body[:300].split()).replace(SB.SKEY, '***')
                    say(f'::warning::{p}쪽 XML 아닌 응답({len(body):,}자): {head or "(빈 응답)"}')
                raise RuntimeError('JSON 아닌 응답')
            code = x.findtext('RESULT/CODE') or x.findtext('CODE') or ''
            if x.tag != SVC:
                if code == 'INFO-200':
                    return ([], 0) if day else []
                raise RuntimeError(f"{code} {x.findtext('RESULT/MESSAGE') or x.findtext('MESSAGE')}")
            if code and code != 'INFO-000':
                if code == 'INFO-200':
                    return ([], 0) if day else []
                raise RuntimeError(f"{code} {x.findtext('RESULT/MESSAGE')}")
            rows = [y for y in (keep({c.tag: (c.text or '') for c in r}) for r in x.iter('row')) if y]
            return (rows, int(x.findtext('list_total_count') or 0)) if day else rows
        except Exception as e:
            msg = (str(e) or type(e).__name__).replace(SB.SKEY, '***')
            if 'JSON' not in msg:
                with LOCK:
                    STAT['timeout' if 'timed out' in msg or 'timeout' in msg.lower() else 'other'] += 1
            if i == len(waits):
                raise RuntimeError(f'{p}쪽: {msg}')
            time.sleep(waits[i])


def fetch_block(b, total):
    """블록 b(50쪽)를 받음. 1차 실패한 쪽만 블록 끝에서 다시. 그래도 빠지면 예외(블록을 올리지 않음)"""
    pages = [p for p in (b * BLOCK + i for i in range(BLOCK)) if p * 1000 < total]
    got, failed = {}, []
    def first(p):
        try:
            got[p] = get_page(p, total, waits=[10])
        except Exception:
            with LOCK:
                failed.append(p)
    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(first, pages))
    with LOCK:
        STAT['pages'] += len(pages); STAT['retry_pages'] += len(failed)
    if failed:
        def again(p):
            got[p] = get_page(p, total, waits=[30, 60])
            with LOCK:
                STAT['retry_ok'] += 1
        with ThreadPoolExecutor(min(WORKERS, 3)) as ex:
            errs = [f.exception() for f in [ex.submit(again, p) for p in sorted(failed)]]
        errs = [e for e in errs if e]
        if errs:
            raise RuntimeError(f'{len(errs)}쪽 끝내 실패 — 예: {errs[0]}')
    return [x for p in pages for x in got[p]]


def aggregate(names, total):
    os.makedirs(WORK, exist_ok=True)
    for pat in ('expos_*.csv.gz', 'e50_*.csv.gz'):
        ghc('release', 'download', TAG, '-D', WORK, '--pattern', pat, '--clobber', check=False)
    seen = set(); ho = {}
    bpath = os.path.join(WORK, BASE)
    with gzip.open(bpath, 'wt', encoding='utf-8', newline='') as bf:
        w = csv.writer(bf)
        for n in sorted(names):
            with gzip.open(os.path.join(WORK, n), 'rt', encoding='utf-8') as f:
                for sn, k, bd, a in csv.reader(f):
                    if sn in seen:
                        continue
                    seen.add(sn); w.writerow([sn, k, bd, a])
                    key = (k, bd)
                    ho[key] = ho.get(key, 0) + float(a)
    ghc('release', 'upload', TAG, bpath, '--clobber')
    T = {}
    for (k, bd), a in ho.items():
        T.setdefault(k, []).append(a)
    out = {k: pack(v) for k, v in T.items()}
    out['_meta'] = {'built': now_kst().strftime('%Y%m%d'), 'rows': total, 'units': len(ho), 'lots': len(T), 'fmt': 'xml',
                    'src': '서울 열린데이터광장 서울시 건축물대장 전유공유면적표(vBigDjrExposPubuseArea)'}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    shutil.rmtree(WORK, ignore_errors=True)
    for n in list(names) + [DELTA]:   # 집계가 끝난 블록·변경분은 지움(이후는 변경분만 매일 받음)
        ghc('release', 'delete-asset', TAG, n, '-y', check=False)
    # 블록을 받는 동안 바뀐 줄도 잡도록 변경분은 7일 전부터
    save_inc({'until': (now_kst().date() - datetime.timedelta(days=7)).isoformat(), 'rows': 0, 'lots': 0})
    return len(ho), len(T)


# ---------- 매일 변경분 ----------
def save_inc(d):
    with open(INC, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, separators=(',', ':'))


def fetch_day(day):
    """WORK_DTTM이 day인 줄 전부(아파트 전유만). 쪽 하나라도 끝내 실패하면 예외(그날을 처리하지 않음)"""
    rows, total = get_page(0, 1000, [10, 30, 60], day)
    if total <= 1000:
        return rows, total
    with ThreadPoolExecutor(WORKERS) as ex:
        rest = list(ex.map(lambda p: get_page(p, total, [10, 30, 60], day)[0], range(1, math.ceil(total / 1000))))
    return rows + [x for r in rest for x in r], total


def pack(areas):
    """호별 전유면적 목록 → {평형(정수㎡): [세대수, 최소, 최대] (+ 한 평형 안에 전유면적이 2가지 이상이면 {면적(소수 2자리): 세대수})}
    예: 나인원한남 244㎡형 = 244.35㎡ 114세대 + 244.85㎡ 10세대처럼 같은 평형 안의 세부 면적(펜트하우스 등)을 구분해 볼 수 있게 함"""
    t = {}
    for a in areas:
        c = t.setdefault(str(int(math.floor(a))), [0, a, a, {}])
        c[0] += 1; c[1] = min(c[1], a); c[2] = max(c[2], a)
        e = f'{a:.2f}'; c[3][e] = c[3].get(e, 0) + 1
    out = {}
    for py, v in sorted(t.items(), key=lambda x: int(x[0])):
        out[py] = [v[0], round(v[1], 2), round(v[2], 2)] + ([dict(sorted(v[3].items()))] if len(v[3]) > 1 else [])
    return out


def types_of(rows):
    """[(면적일련번호, 대장일련번호, 면적)] → pack() 형식"""
    ho = {}
    for sn, bd, a in rows:
        ho[bd] = ho.get(bd, 0) + a
    return pack(list(ho.values()))


def incremental():
    T = json.load(open(OUT, encoding='utf-8'))
    meta = T.get('_meta', {})
    inc = json.load(open(INC, encoding='utf-8')) if os.path.exists(INC) else \
        {'until': datetime.datetime.strptime(meta['built'], '%Y%m%d').strftime('%Y-%m-%d'), 'new': [], 'rows': 0}
    today = now_kst().date()
    d = datetime.date.fromisoformat(inc['until'])   # 마지막 날은 다시 받음(그날 뒤늦게 바뀐 줄까지)
    days = []
    while d <= today:
        days.append(d.isoformat()); d += datetime.timedelta(days=1)
    os.makedirs(WORK, exist_ok=True)
    for a in (DELTA, BASE):
        ghc('release', 'download', TAG, '-D', WORK, '--pattern', a, '--clobber', check=False)
    D = {}
    if os.path.exists(os.path.join(WORK, DELTA)):
        with gzip.open(os.path.join(WORK, DELTA), 'rt', encoding='utf-8') as f:
            for sn, k, bd, a in csv.reader(f):
                D[sn] = (k, bd, float(a))
    n0, got, calls, until = len(D), 0, 0, inc['until']
    for day in days:
        try:
            rows, total = fetch_day(day)
        except Exception as e:
            say(f'::warning::{day} 변경분 받기 실패(다음 실행에서 다시): {e}'); break
        calls += max(1, math.ceil(total / 1000))
        for sn, k, bd, a in rows:
            D[sn] = (k, bd, a)
        got += len(rows); until = day
        say(f'{day}: 바뀐 줄 {total:,} 중 아파트 전유 {len(rows):,}')
    by, changed = {}, 0
    if os.path.exists(os.path.join(WORK, BASE)):
        # 기준본이 있으면: 변경분이 닿은 단지(다른 단지로 옮겨 간 줄의 예전 단지 포함)를 기준본+변경분으로 다시 셈
        bp = os.path.join(WORK, BASE)
        touched = {k for k, bd, a in D.values()}
        with gzip.open(bp, 'rt', encoding='utf-8') as f:
            for sn, k, bd, a in csv.reader(f):
                if sn in D:
                    touched.add(k)
        by = {k: [] for k in touched}
        with gzip.open(bp, 'rt', encoding='utf-8') as f:
            for sn, k, bd, a in csv.reader(f):
                if k in touched and sn not in D:
                    by[k].append((sn, bd, float(a)))
        for sn, (k, bd, a) in D.items():
            by[k].append((sn, bd, a))
    else:
        base = set(T) - {'_meta'} - set(inc.get('new', []))
        for sn, (k, bd, a) in D.items():
            if k not in base:
                by.setdefault(k, []).append((sn, bd, a))
    for k, rows in by.items():
        t = types_of(rows) if rows else None
        if T.get(k) != t:
            if t: T[k] = t
            else: T.pop(k, None)
            changed += 1
    new = sorted(by)
    if changed:
        with open(OUT, 'w', encoding='utf-8') as f:
            json.dump(T, f, ensure_ascii=False, separators=(',', ':'))
    if len(D) != n0:
        path = os.path.join(WORK, DELTA)
        with gzip.open(path, 'wt', encoding='utf-8', newline='') as f:
            csv.writer(f).writerows([sn, k, bd, a] for sn, (k, bd, a) in D.items())
        ghc('release', 'upload', TAG, path, '--clobber')
    save_inc({'until': until, 'rows': len(D), 'lots': len(new)} | ({} if os.path.exists(os.path.join(WORK, BASE)) else {'new': new}))
    shutil.rmtree(WORK, ignore_errors=True)
    msg = (f'타입별 세대수 변경분: {days[0]}~{until} 호출 {calls}번, 아파트 전유 {got:,}줄'
           f' → 쌓인 변경분 {len(D):,}줄, 다시 센 단지 {len(new)}곳(값이 바뀐 단지 {changed}곳)'
           f' / 전체 집계본 {meta.get("built")}')
    say(msg)
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write('left=0\ndone=0\n')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')


def main():
    if not SB.SKEY:
        say('SEOUL_KEY 없음 — 건너뜀'); return
    have = assets()
    if os.path.exists(OUT) and not (FULL or have):   # 전체 집계본이 있고, 전체 다시 받기 중이 아니면 변경분만
        incremental(); return
    _, total = SB.page(SVC, 1, 1)
    nblocks = math.ceil(math.ceil(total / 1000) / BLOCK)
    todo = [b for b in range(nblocks) if b not in covered(have)]
    say(f'전유공유면적표 {total:,}줄 = {nblocks}블록, 남은 블록 {len(todo)}개')
    done = 0
    os.makedirs(WORK, exist_ok=True)
    for b in todo:
        if time.time() - T0 > MINUTES * 60:
            break
        t = time.time()
        try:
            rows = fetch_block(b, total)
        except Exception as e:
            say(f'::warning::블록 {b} 실패(다음 실행에서 다시): {e}'); continue
        name = new_name(b); path = os.path.join(WORK, name)
        with gzip.open(path, 'wt', encoding='utf-8', newline='') as f:
            csv.writer(f).writerows(rows)
        ghc('release', 'upload', TAG, path, '--clobber')
        os.remove(path); done += 1; have.add(name)
        say(f'블록 {b + 1}/{nblocks}: 아파트 전유 {len(rows):,}줄 ({time.time() - t:.0f}초)')
    left = nblocks - len(covered(have) & set(range(nblocks)))
    msg = (f'타입별 세대수 수집: 이번 실행 {done}블록, 남은 블록 {left}/{nblocks}'
           f' (쪽 {STAT["pages"]:,} 중 1차 실패 {STAT["retry_pages"]:,} → 다시 받아 성공 {STAT["retry_ok"]:,};'
           f' 실패 요청 JSON 아님 {STAT["nonjson"]:,}·시간초과 {STAT["timeout"]:,}·기타 {STAT["other"]:,}, 동시 {WORKERS})')
    if left == 0:
        units, lots = aggregate(have, total)
        msg += f' → 집계 완료: 아파트 {units:,}호, 단지 {lots:,}곳'
    say(msg)
    if os.environ.get('GITHUB_OUTPUT'):   # 워크플로가 이어서 다시 실행할지 판단(이번에 1블록 이상 받았고 남은 블록이 있을 때만)
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'left={left}\ndone={done}\n')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')


if __name__ == '__main__':
    main()
