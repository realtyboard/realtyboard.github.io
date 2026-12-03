"""타입별 세대수 — 서울 열린데이터광장 건축물대장 전유공유면적표(vBigDjrExposPubuseArea, 약 2천만 줄) 전체를 이어받기로 수집

- 1,000줄씩 동시에 받아(기본 5개) 50쪽(5만 줄) 단위 블록으로 나눔. 블록마다 아파트 전유 부분만 골라
  [면적일련번호, 단지(구|법정동|지번), 대장일련번호(=호), 면적] 을 csv.gz로 GitHub Release 'bldg-expos'에 올림(e50_NNNN.csv.gz)
- 쪽 하나가 실패해도 바로 버리지 않음: 1차(재시도 1회, 10초 뒤)에서 실패한 쪽만 블록 끝에서 다시 받음(30·60초 뒤).
  그래도 빠진 쪽이 있으면 그 블록은 올리지 않고 다음 실행에서 다시 받음(빠진 채로 집계하지 않음)
- JSON이 아닌 응답은 본문 앞부분을 로그에 남김(원인 확인용, 인증키는 가림)
- 예전 200쪽 블록(expos_NNNN.csv.gz)도 그대로 씀: 예전 블록 b = 새 블록 4b~4b+3
- 실행 시간이 다 되면 멈추고, 다음 실행이 빠진 블록부터 이어서 받음
- 모든 블록이 모이면: 면적일련번호로 중복 제거 → 호(대장일련번호)별 전유면적 합 → 단지·전용면적 정수(㎡)별 세대수
  → data/bldg_types.json {단지: {평형: [세대수, 최소면적, 최대면적]}, '_meta': {...}}
- 다 모은 뒤 180일이 지나면 블록을 지우고 처음부터 다시 받음
- 환경변수: SEOUL_KEY, GH_TOKEN, EXPOS_MINUTES(최대 실행 분, 기본 320), EXPOS_WORKERS(기본 5)
"""
import os, sys, csv, gzip, json, time, math, shutil, subprocess, threading, urllib.request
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
REFRESH_DAYS = 180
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


def get_page(p, total, waits):
    """p쪽(1,000줄) 받기. waits = 실패 뒤 기다릴 초 목록(길이 = 재시도 횟수)"""
    a, b = p * 1000 + 1, min(p * 1000 + 1000, total)
    url = SB.API.format(key=SB.SKEY, svc=SVC, a=a, b=b)
    for i in range(len(waits) + 1):
        body = ''
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                body = r.read().decode('utf-8', 'replace')
            try:
                j = json.loads(body)
            except ValueError:
                with LOCK:
                    STAT['nonjson'] += 1; n = STAT['nonjson']
                if n <= 15:
                    head = ' '.join(body[:300].split()).replace(SB.SKEY, '***')
                    say(f'::warning::{p}쪽 JSON 아닌 응답({len(body):,}자): {head or "(빈 응답)"}')
                raise RuntimeError('JSON 아닌 응답')
            blk = j.get(SVC)
            if not blk:
                res = j.get('RESULT', {})
                if res.get('CODE') == 'INFO-200':
                    return []
                raise RuntimeError(f"{res.get('CODE')} {res.get('MESSAGE')}")
            return [x for x in map(keep, blk.get('row', [])) if x]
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
    for n in sorted(names):
        with gzip.open(os.path.join(WORK, n), 'rt', encoding='utf-8') as f:
            for sn, k, bd, a in csv.reader(f):
                if sn in seen:
                    continue
                seen.add(sn)
                key = (k, bd)
                ho[key] = ho.get(key, 0) + float(a)
    T = {}
    for (k, bd), a in ho.items():
        py = str(int(math.floor(a)))
        c = T.setdefault(k, {}).setdefault(py, [0, a, a])
        c[0] += 1; c[1] = min(c[1], a); c[2] = max(c[2], a)
    out = {k: {py: [v[0], round(v[1], 2), round(v[2], 2)] for py, v in sorted(t.items(), key=lambda x: int(x[0]))} for k, t in T.items()}
    out['_meta'] = {'built': now_kst().strftime('%Y%m%d'), 'rows': total, 'units': len(ho), 'lots': len(T),
                    'src': '서울 열린데이터광장 서울시 건축물대장 전유공유면적표(vBigDjrExposPubuseArea)'}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    shutil.rmtree(WORK, ignore_errors=True)
    for n in names:   # 집계가 끝난 블록은 지움(다음 갱신 주기에 처음부터 다시 받음)
        ghc('release', 'delete-asset', TAG, n, '-y', check=False)
    return len(ho), len(T)


def main():
    if not SB.SKEY:
        say('SEOUL_KEY 없음 — 건너뜀'); return
    have = assets()
    if os.path.exists(OUT):
        meta = json.load(open(OUT, encoding='utf-8')).get('_meta', {})
        age = (now_kst().date() - datetime_from(meta.get('built'))).days if meta.get('built') else 9999
        if age < REFRESH_DAYS:
            say(f'타입별 세대수: {meta.get("built")} 집계본 사용 중(다시 받기까지 {REFRESH_DAYS - age}일)'); return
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


def datetime_from(s):
    import datetime
    return datetime.datetime.strptime(s, '%Y%m%d').date()


if __name__ == '__main__':
    main()
