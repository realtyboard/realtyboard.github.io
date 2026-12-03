"""타입별 세대수 — 서울 열린데이터광장 건축물대장 전유공유면적표(vBigDjrExposPubuseArea, 약 2천만 줄) 전체를 이어받기로 수집

- 1,000줄씩 동시에 받아(기본 10개) 200쪽(20만 줄) 단위 블록으로 나눔. 블록마다 아파트 전유 부분만 골라
  [면적일련번호, 단지(구|법정동|지번), 대장일련번호(=호), 면적] 을 csv.gz로 GitHub Release 'bldg-expos'에 올림
- 실행 시간이 다 되면 멈추고, 다음 실행이 빠진 블록부터 이어서 받음
- 모든 블록이 모이면: 면적일련번호로 중복 제거 → 호(대장일련번호)별 전유면적 합 → 단지·전용면적 정수(㎡)별 세대수
  → data/bldg_types.json {단지: {평형: [세대수, 최소면적, 최대면적]}, '_meta': {...}}
- 다 모은 뒤 180일이 지나면 블록을 지우고 처음부터 다시 받음
- 환경변수: SEOUL_KEY, GH_TOKEN, EXPOS_MINUTES(최대 실행 분, 기본 320), EXPOS_WORKERS(기본 10)
"""
import os, sys, csv, gzip, json, time, math, shutil, subprocess
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import ROOT, now_kst
import seoul_bldg as SB

SVC = 'vBigDjrExposPubuseArea'
TAG = 'bldg-expos'
BLOCK = 200                       # 쪽(1,000줄) 단위
MINUTES = float(os.environ.get('EXPOS_MINUTES', '320'))
WORKERS = int(os.environ.get('EXPOS_WORKERS', '10'))
OUT = os.path.join(ROOT, 'data', 'bldg_types.json')
WORK = os.path.join(ROOT, 'expos_work')
REFRESH_DAYS = 180
T0 = time.time()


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
    return set(x for x in r.stdout.split() if x.startswith('expos_'))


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


def fetch_block(b, total):
    pages = [b * BLOCK + i for i in range(BLOCK)]
    pages = [p for p in pages if p * 1000 < total]
    def one(p):
        rows, _ = SB.page(SVC, p * 1000 + 1, min(p * 1000 + 1000, total), tries=5, timeout=180)
        return [x for x in map(keep, rows) if x]
    out = []
    with ThreadPoolExecutor(WORKERS) as ex:
        for part in ex.map(one, pages):
            out += part
    return out


def aggregate(names, total):
    os.makedirs(WORK, exist_ok=True)
    ghc('release', 'download', TAG, '-D', WORK, '--pattern', 'expos_*.csv.gz', '--clobber')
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
    todo = [b for b in range(nblocks) if f'expos_{b:04d}.csv.gz' not in have]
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
        name = f'expos_{b:04d}.csv.gz'; path = os.path.join(WORK, name)
        with gzip.open(path, 'wt', encoding='utf-8', newline='') as f:
            csv.writer(f).writerows(rows)
        ghc('release', 'upload', TAG, path, '--clobber')
        os.remove(path); done += 1; have.add(name)
        say(f'블록 {b + 1}/{nblocks}: 아파트 전유 {len(rows):,}줄 ({time.time() - t:.0f}초)')
    left = nblocks - len([b for b in range(nblocks) if f'expos_{b:04d}.csv.gz' in have])
    msg = f'타입별 세대수 수집: 이번 실행 {done}블록, 남은 블록 {left}/{nblocks}'
    if left == 0:
        units, lots = aggregate(have, total)
        msg += f' → 집계 완료: 아파트 {units:,}호, 단지 {lots:,}곳'
    say(msg)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')


def datetime_from(s):
    import datetime
    return datetime.datetime.strptime(s, '%Y%m%d').date()


if __name__ == '__main__':
    main()
