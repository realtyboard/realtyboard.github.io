"""한국부동산원 지가변동률 갱신 → site/data/land.json

- 자료: R-ONE Open API 「전국지가변동률조사」 (월) 지역별 지가변동률 (통계표 A_2024_00903, 항목 100001 변동률 %)
- 범위: 서울, 25개 자치구, 그 아래 읍면동(부동산원이 공표하는 동만). 2006.01부터.
- 처음 실행(또는 새로 생긴 지역)은 지역별로 전체 기간을 받고, 이후엔 최근 7개월을 전 지역 한 번에 받아 덮어씀(수정 공표 반영).
- 동 단위는 하루 시간 한도(LAND_MINUTES, 기본 40분) 안에서 채우고, 못 채운 동은 다음 실행 때 이어서 받음.
- 환경변수: REB_KEY(필수, 없으면 건너뜀), LAND_MINUTES
- 지역 코드는 통계표마다 달라서(아파트 지수표의 500008=서울, 이 표의 500008=부산) 이름(CLS_FULLNM)으로 찾아 씀.
"""
import os, json, time, datetime, urllib.parse, urllib.request

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), '..'))
OUT = os.path.join(ROOT, 'site', 'data', 'land.json')
KST = datetime.timezone(datetime.timedelta(hours=9))
REB_URL = 'https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do'
TABLE = 'A_2024_00903'
START = 200601
RECENT = 7  # 매일 다시 받는 최근 개월 수
REB_KEY = ''.join(ch for ch in os.environ.get('REB_KEY', '') if ch.isascii() and ch.isalnum())
MINUTES = float(os.environ.get('LAND_MINUTES', '40'))
GU = ['종로구', '중구', '용산구', '성동구', '광진구', '동대문구', '중랑구', '성북구', '강북구', '도봉구', '노원구', '은평구', '서대문구',
      '마포구', '양천구', '강서구', '구로구', '금천구', '영등포구', '동작구', '관악구', '서초구', '강남구', '송파구', '강동구']
EXTRA = ['부천시']   # 상업업무용 추가 지역(scripts/update.py EXTRA와 같게). 시 단위만 받음
SUMMARY = []


def say(msg, bad=False):
    if REB_KEY:
        msg = msg.replace(REB_KEY, '***')
    print(('::warning::' if bad else '') + msg)
    SUMMARY.append(('- ⚠️ ' if bad else '- ') + msg)


def now_kst():
    return datetime.datetime.now(KST)


def add_month(ym, k):
    y, m = divmod(ym, 100)
    m += k
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return y * 100 + m


def months(a, b):
    out, m = [], a
    while m <= b:
        out.append(m)
        m = add_month(m, 1)
    return out


def reb_call(params, tries=10):
    """R-ONE 서버가 요청 일부를 응답 없이 끊는 경우가 잦아 짧은 간격으로 여러 번 다시 시도"""
    q = urllib.parse.urlencode({'KEY': REB_KEY, 'Type': 'json', 'STATBL_ID': TABLE, 'DTACYCLE_CD': 'MM', 'ITM_ID': '100001', **params})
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
        res = j.get('RESULT', j)
        if isinstance(res, dict) and res.get('CODE') == 'INFO-200':  # 해당 자료 없음
            return [], 0
        raise RuntimeError(json.dumps(res, ensure_ascii=False)[:200])
    head = [h for b in blk for h in b.get('head', [])]
    total = next((h['list_total_count'] for h in head if 'list_total_count' in h), 0)
    return [x for b in blk for x in b.get('row', [])], total


def fetch_all(params):
    """페이지(1,000행)를 넘기며 전부 받음"""
    out, page = [], 1
    while True:
        rows, total = reb_call({**params, 'pIndex': page, 'pSize': 1000})
        out += rows
        if not rows or len(out) >= total:
            return out, page
        page += 1
        time.sleep(0.2)


def key_of(full):
    """'서울' → '서울', '서울>강남구' → '강남구', '서울>강남구>역삼동' → '강남구 역삼동' (중간 묶음 단계가 끼어 있어도 구 이름으로 찾음)"""
    p = [x.strip() for x in str(full or '').split('>')]
    if len(p) == 2 and p[0].startswith('경기') and p[1] in EXTRA:   # 서울 밖 추가 지역(시 단위만)
        return p[1]
    if not p or p[0] != '서울':
        return None
    if len(p) == 1:
        return '서울'
    gi = next((i for i, x in enumerate(p) if x in GU), None)
    if gi is None:
        return None
    if len(p) == gi + 1:
        return p[gi]
    if len(p) == gi + 2:
        return f'{p[gi]} {p[gi + 1]}'
    return None


def put(series, key, ym, v):
    if v in (None, ''):
        return False
    v = round(float(v), 3)
    s = series.setdefault(key, {})
    if s.get(ym) == v:
        return False
    s[ym] = v
    return True


def load():
    try:
        with open(OUT, encoding='utf-8') as f:
            d = json.load(f)
        st = int(d['start'])
        return {k: {add_month(st, i): v for i, v in enumerate(arr) if v is not None} for k, arr in d['rates'].items()}, set(d.get('full') or [])
    except FileNotFoundError:
        return {}, set()


def save(series, full_keys, ids):
    last = max(max(s) for s in series.values() if s)
    first = min(min(s) for s in series.values() if s)
    span = months(first, last)
    order = ['서울'] + [g for g in GU if g in series] + [g for g in EXTRA if g in series] + sorted(k for k in series if ' ' in k)
    out = {
        'src': '한국부동산원 전국지가변동률조사 (월) 지역별 지가변동률',
        'table': TABLE, 'unit': '%', 'start': str(first), 'last': str(last),
        'updated': now_kst().strftime('%Y-%m-%d %H:%M'),
        'full': sorted(k for k in full_keys if k in series),
        'rates': {k: [series[k].get(m) for m in span] for k in order if k in series},
    }
    # 뒤쪽 빈 값 줄이기
    for k, arr in out['rates'].items():
        while arr and arr[-1] is None:
            arr.pop()
    tmp = OUT + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, OUT)
    return last


def main():
    if not REB_KEY:
        say('REB_KEY가 없어 지가변동률 갱신을 건너뜁니다.', bad=True)
        return
    t0 = time.time()
    series, full_keys = load()
    end = int(f'{now_kst():%Y%m}')
    changed = False

    # 1) 최근 7개월 전 지역 → 서울만 추려 덮어쓰기 + 지역 코드 확인
    a = add_month(end, -RECENT)
    rows, pages = fetch_all({'START_WRTTIME': a, 'END_WRTTIME': end})
    ids = {}
    for r in rows:
        k = key_of(r.get('CLS_FULLNM'))
        if not k:
            continue
        ids[k] = r.get('CLS_ID')
        changed |= put(series, k, int(r['WRTTIME_IDTFR_ID']), r.get('DTA_VAL'))
    miss = [g for g in ['서울'] + GU if g not in ids]
    if miss:
        raise RuntimeError(f'최근 자료에서 서울·자치구를 찾지 못함: {", ".join(miss[:5])} (받은 행 {len(rows)})')
    ndong = sum(1 for k in ids if ' ' in k)
    for g in EXTRA:
        if g not in ids:
            say(f'지가변동률: {g}을(를) 최근 자료에서 찾지 못함', bad=True)
    say(f'지가변동률 최근 {RECENT}개월: {pages}쪽, 서울·25개 구·동 {ndong}곳')

    # 2) 전체 기간이 아직 없는 지역은 지역별로 2006.01부터 (서울·구 먼저, 동은 시간 한도 안에서)
    todo = [k for k in ['서울'] + GU + [g for g in EXTRA if g in ids] if k not in full_keys] + sorted(k for k in ids if ' ' in k and k not in full_keys)
    done, failed = 0, []
    for k in todo:
        if ' ' in k and time.time() - t0 > MINUTES * 60:
            break
        try:
            hist, _ = fetch_all({'CLS_ID': ids[k], 'START_WRTTIME': START, 'END_WRTTIME': end})
            for r in hist:
                if key_of(r.get('CLS_FULLNM')) != k:
                    raise RuntimeError(f'지역 코드 불일치: {ids[k]} {r.get("CLS_FULLNM")}')
                changed |= put(series, k, int(r['WRTTIME_IDTFR_ID']), r.get('DTA_VAL'))
            full_keys.add(k)
            changed = True
            done += 1
        except Exception as e:
            if ' ' not in k:
                raise
            failed.append(k)
            say(f'{k} 전체 기간 받기 실패(다음 실행 때 다시): {e}', bad=True)
        time.sleep(0.2)
    left = len([k for k in ids if k not in full_keys])
    if todo:
        say(f'전체 기간 새로 받음 {done}곳' + (f', 남은 동 {left}곳은 다음 실행 때 이어서' if left else ''))

    if changed:
        last = save(series, full_keys, ids)
        say(f'지가변동률 저장: {str(last)[:4]}.{str(last)[4:]}까지 공표분')
    else:
        say('지가변동률: 바뀐 것 없음')


if __name__ == '__main__':
    try:
        main()
    finally:
        s = os.environ.get('GITHUB_STEP_SUMMARY')
        if s and SUMMARY:
            with open(s, 'a', encoding='utf-8') as f:
                f.write(f'### 지가변동률 {now_kst():%Y-%m-%d %H:%M} KST\n' + '\n'.join(SUMMARY) + '\n')
