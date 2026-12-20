"""매일 자동 실행: 서울 25개 구 + 서울 밖 추가 지역(EXTRA)의 최근 N개월 상업업무용 매매를 API로 다시 받아 기존 데이터의 같은 기간을 교체.
추가 지역은 처음 한 번 자료 시작(2006.01)부터 모두 받음(site/data/regions.json에 기록)."""
import os, sys, json, time, datetime, urllib.parse, urllib.request
from collections import Counter
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(__file__))
import rtdata

KEY = os.environ.get('DATA_GO_KR_KEY', '').strip()
MONTHS = int(os.environ.get('RT_MONTHS', '3'))
URL = os.environ.get('RT_URL', 'https://apis.data.go.kr/1613000/RTMSDataSvcNrgTrade/getRTMSDataSvcNrgTrade')
DATA = os.path.join(os.path.dirname(__file__), '..', 'site', 'data')
SEOUL = {'종로구': '11110', '중구': '11140', '용산구': '11170', '성동구': '11200', '광진구': '11215', '동대문구': '11230',
         '중랑구': '11260', '성북구': '11290', '강북구': '11305', '도봉구': '11320', '노원구': '11350', '은평구': '11380',
         '서대문구': '11410', '마포구': '11440', '양천구': '11470', '강서구': '11500', '구로구': '11530', '금천구': '11545',
         '영등포구': '11560', '동작구': '11590', '관악구': '11620', '서초구': '11650', '강남구': '11680', '송파구': '11710', '강동구': '11740'}
# 서울 밖 추가 지역: 구 이름 자리에 시 이름을 넣어 저장. 부천시는 시기마다 지역코드가 달라(2016.06까지 원미·소사·오정구,
# 2016.07~2023.12 부천시 하나, 2024.01부터 원미·소사·오정구 새 코드) 매달 모든 코드를 조회하고, 코드끼리 겹친 거래는 한 번만 셈
EXTRA = {'부천시': ['41190', '41192', '41194', '41196', '41195', '41197', '41199']}
EXTRA_FROM = '200601'
REGIONS = os.path.join(DATA, 'regions.json')


def fail(msg):
    print('::error::' + msg.replace(KEY, '***') if KEY else msg)
    sys.exit(1)


def fetch(lawd, ym, page):
    q = urllib.parse.urlencode({'serviceKey': KEY, 'LAWD_CD': lawd, 'DEAL_YMD': ym, 'numOfRows': 1000, 'pageNo': page})
    last = None
    # 공공데이터포털이 해외 접속에 가끔 수 분간 응답하지 않아(2026-12-18·20 시간 초과로 실패) 간격을 늘려 6번까지 다시 시도(최대 약 5분 대기)
    for t in range(6):
        try:
            with urllib.request.urlopen(f'{URL}?{q}', timeout=40) as r:
                return r.read().decode('utf-8')
        except Exception as e:
            last = e
            if t < 5:
                time.sleep(10 * (t + 1))
    raise last


def pick(it, n):
    v = it.findtext(n)
    return v.strip() if v else ''

CALLS = 0


def month_items(code, ym, label, soft=False):
    """한 지역코드·한 달 거래(여러 쪽). soft: 그 코드가 그 시기에 없어 API가 오류를 주면 0건으로 봄(추가 지역의 개편 전후 코드)"""
    global CALLS
    out, page = [], 1
    while True:
        try:
            text = fetch(code, ym, page)
        except Exception as e:
            fail(f'{label} {ym} 조회 실패: {e}' + (' — 해외(GitHub 서버)에서의 접속이 막혔을 수 있습니다.' if CALLS == 0 else ''))
        try:
            x = ET.fromstring(text)
        except ET.ParseError:
            fail('응답을 읽지 못했습니다: ' + text[:300])
        auth = x.findtext('.//returnAuthMsg')
        if auth:
            fail(f'인증 오류: {auth}')
        rc = x.findtext('.//resultCode')
        if rc and rc not in ('00', '000'):
            if soft:
                print(f'  {label} {code} {ym}: API [{rc}] {x.findtext(".//resultMsg")} → 0건으로 봄')
                return out
            fail(f'API 오류 [{rc}] {x.findtext(".//resultMsg")}')
        out += x.findall('.//item')
        total = int(x.findtext('.//totalCount') or 0)
        CALLS += 1
        if page * 1000 >= total:
            break
        page += 1
    time.sleep(0.2)
    return out


def to_rec(it, g):
    mon = pick(it, 'dealMonth').zfill(2)
    return rtdata.rec(pick(it, 'buildingType'), g, pick(it, 'umdNm'), pick(it, 'jibun'), pick(it, 'landUse'),
                      pick(it, 'buildingUse'), pick(it, 'buildingAr'), pick(it, 'plottageAr'), pick(it, 'dealAmount'),
                      pick(it, 'floor'), pick(it, 'buyerGbn'), pick(it, 'slerGbn'), pick(it, 'dealYear') + mon,
                      pick(it, 'dealDay'), pick(it, 'shareDealingType'), pick(it, 'buildYear'), pick(it, 'cdealDay'),
                      pick(it, 'dealingGbn'))


def get_rows(g, codes, yms):
    """여러 지역코드를 같은 이름(g)으로 받음. 같은 달에 두 코드가 같은 거래를 함께 주면(개편 전후 코드) 한 번만 셈:
    같은 내용 거래의 건수는 코드별 건수 중 큰 값"""
    out = []
    for ym in yms:
        per = [Counter(json.dumps(to_rec(it, g), ensure_ascii=False, sort_keys=True) for it in month_items(c, ym, g, soft=len(codes) > 1)) for c in codes]
        tot = Counter()
        for c in per:
            for k, v in c.items():
                tot[k] = max(tot[k], v)
        for k, v in tot.items():
            out += [json.loads(k)] * v
    return out


def all_months(a, b):
    y, m = int(a[:4]), int(a[4:])
    out = []
    while f'{y}{m:02d}' <= b:
        out.append(f'{y}{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def main():
    if not KEY:
        fail('DATA_GO_KR_KEY 비밀값이 없습니다. 저장소 Settings → Secrets and variables → Actions에 등록하세요.')
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    yms = []
    y, m = now.year, now.month
    for _ in range(MONTHS):
        yms.append(f'{y}{m:02d}')
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    yms.reverse()
    print(f'갱신 기간: {yms[0]} ~ {yms[-1]} (서울 25개 구 + {", ".join(EXTRA)})')

    fresh = []
    for g, code in SEOUL.items():
        got = get_rows(g, [code], yms)
        fresh += got
        print(f'  {g:<6} {len(got):>5}건')
    reg = json.load(open(REGIONS, encoding='utf-8')) if os.path.exists(REGIONS) else {}
    hist = {}   # 처음 넣는 추가 지역: 자료 시작부터 전부
    for g, codes in EXTRA.items():
        if g in reg:
            got = get_rows(g, codes, yms)
            fresh += got
            print(f'  {g:<6} {len(got):>5}건')
        else:
            ms = all_months(EXTRA_FROM, yms[-1])
            hist[g] = [r for r in get_rows(g, codes, ms) if r['amt'] is not None]
            print(f'  {g} 처음 수집 {ms[0]}~{ms[-1]}: {len(hist[g]):,}건 (조회 {len(ms) * len(codes):,}회)')
            if not hist[g]:
                fail(f'{g} 처음 수집이 0건입니다. 지역코드를 확인하세요.')

    fresh = [r for r in fresh if r['amt'] is not None]
    man, old = rtdata.load(DATA)
    lo, hi = int(yms[0] + '00'), int(yms[-1] + '99')
    keep = [r for r in old if not (lo <= r['date'] <= hi) and r['gu'] not in hist]
    replaced = len(old) - len(keep)
    if not fresh and replaced > 50:
        fail(f'새로 받은 거래가 0건입니다(기존 같은 기간 {replaced}건). 데이터를 바꾸지 않고 멈춥니다.')
    man = rtdata.save(DATA, keep + fresh + [r for v in hist.values() for r in v], now.date().isoformat(), now.strftime('%Y-%m-%d %H:%M'))
    for g, v in hist.items():
        reg[g] = {'from': EXTRA_FROM, 'added': now.date().isoformat(), 'n': len(v), 'codes': EXTRA[g]}
    if hist:
        with open(REGIONS, 'w', encoding='utf-8') as f:
            json.dump(reg, f, ensure_ascii=False, indent=1)
    print(f'완료: 같은 기간 기존 {replaced}건 → 새 {len(fresh)}건, 전체 {man["n"]}건')
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(f'### 실거래 갱신 {now:%Y-%m-%d %H:%M} KST\n- 기간 {yms[0]}~{yms[-1]}: 기존 {replaced:,}건 → 새 {len(fresh):,}건\n- 전체 {man["n"]:,}건\n')


if __name__ == '__main__':
    main()
