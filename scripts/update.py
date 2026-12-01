"""매일 자동 실행: 서울 25개 구의 최근 N개월 상업업무용 매매를 API로 다시 받아 기존 데이터의 같은 기간을 교체"""
import os, sys, time, datetime, urllib.parse, urllib.request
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


def fail(msg):
    print('::error::' + msg.replace(KEY, '***') if KEY else msg)
    sys.exit(1)


def fetch(lawd, ym, page):
    q = urllib.parse.urlencode({'serviceKey': KEY, 'LAWD_CD': lawd, 'DEAL_YMD': ym, 'numOfRows': 1000, 'pageNo': page})
    last = None
    for t in range(4):
        try:
            with urllib.request.urlopen(f'{URL}?{q}', timeout=40) as r:
                return r.read().decode('utf-8')
        except Exception as e:
            last = e
            time.sleep(3 * (t + 1))
    raise last


def pick(it, n):
    v = it.findtext(n)
    return v.strip() if v else ''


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
    print(f'갱신 기간: {yms[0]} ~ {yms[-1]} (서울 25개 구)')

    fresh, calls = [], 0
    for g, code in SEOUL.items():
        cnt = 0
        for ym in yms:
            page = 1
            while True:
                try:
                    text = fetch(code, ym, page)
                except Exception as e:
                    fail(f'{g} {ym} 조회 실패: {e}' + (' — 해외(GitHub 서버)에서의 접속이 막혔을 수 있습니다.' if calls == 0 else ''))
                try:
                    x = ET.fromstring(text)
                except ET.ParseError:
                    fail('응답을 읽지 못했습니다: ' + text[:300])
                auth = x.findtext('.//returnAuthMsg')
                if auth:
                    fail(f'인증 오류: {auth}')
                rc = x.findtext('.//resultCode')
                if rc and rc not in ('00', '000'):
                    fail(f'API 오류 [{rc}] {x.findtext(".//resultMsg")}')
                for it in x.findall('.//item'):
                    mon = pick(it, 'dealMonth').zfill(2)
                    fresh.append(rtdata.rec(pick(it, 'buildingType'), g, pick(it, 'umdNm'), pick(it, 'jibun'), pick(it, 'landUse'),
                                            pick(it, 'buildingUse'), pick(it, 'buildingAr'), pick(it, 'plottageAr'), pick(it, 'dealAmount'),
                                            pick(it, 'floor'), pick(it, 'buyerGbn'), pick(it, 'slerGbn'), pick(it, 'dealYear') + mon,
                                            pick(it, 'dealDay'), pick(it, 'shareDealingType'), pick(it, 'buildYear'), pick(it, 'cdealDay'),
                                            pick(it, 'dealingGbn')))
                    cnt += 1
                total = int(x.findtext('.//totalCount') or 0)
                if page * 1000 >= total:
                    break
                page += 1
            calls += 1
            time.sleep(0.2)
        print(f'  {g:<6} {cnt:>5}건')

    fresh = [r for r in fresh if r['amt'] is not None]
    man, old = rtdata.load(DATA)
    lo, hi = int(yms[0] + '00'), int(yms[-1] + '99')
    keep = [r for r in old if not (lo <= r['date'] <= hi)]
    replaced = len(old) - len(keep)
    if not fresh and replaced > 50:
        fail(f'새로 받은 거래가 0건입니다(기존 같은 기간 {replaced}건). 데이터를 바꾸지 않고 멈춥니다.')
    man = rtdata.save(DATA, keep + fresh, now.date().isoformat(), now.strftime('%Y-%m-%d %H:%M'))
    print(f'완료: 같은 기간 기존 {replaced}건 → 새 {len(fresh)}건, 전체 {man["n"]}건')
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write(f'### 실거래 갱신 {now:%Y-%m-%d %H:%M} KST\n- 기간 {yms[0]}~{yms[-1]}: 기존 {replaced:,}건 → 새 {len(fresh):,}건\n- 전체 {man["n"]:,}건\n')


if __name__ == '__main__':
    main()
