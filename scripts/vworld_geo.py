"""단지 위치 좌표 → data/geo.json
- 카카오 로컬 API(KAKAO_KEY)가 있으면 카카오 사용(해외 서버에서도 접속됨). 없으면 브이월드(국내 IP에서만 응답 — GitHub 서버에서는 막힘)

- 대상: 실거래(매매·전월세) 원자료에 나온 모든 단지 지번(구|법정동|지번)
- 1차: 지번 주소 '서울특별시 구 법정동 지번'을 지오코더(type=parcel)로 좌표 변환
- 2차(1차 실패 시): 검색 API(장소)로 '구 법정동 단지명' 검색, 결과의 구·동이 같을 때만 채택
- 이미 좌표가 있는 단지는 다시 묻지 않음. 못 찾은 단지는 30일 뒤에 다시 시도
- 결과: {"g": {lot: [경도, 위도, "p"(지번)|"s"(단지명 검색)]}, "miss": {lot: "YYYY-MM-DD"}, "_meta": {...}}
- 환경변수: VWORLD_KEY (GitHub Secrets)
"""
import os, sys, json, time, datetime, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seoul_bldg as SB
from apt_common import read_raw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'data', 'geo.json')
KEY = ''.join(ch for ch in os.environ.get('VWORLD_KEY', '') if ch.isalnum() or ch == '-')
KKEY = ''.join(ch for ch in os.environ.get('KAKAO_KEY', '') if ch.isalnum())
LIMIT = int(os.environ.get('GEO_LIMIT') or 0)   # 시험용: 이 수만큼만 처리
RETRY_DAYS = 30
WORKERS = 4
MINUTES = float(os.environ.get('GEO_MINUTES', '40'))   # 한 번 실행에 쓰는 최대 시간(남으면 다음 실행에서 이어서)


LAST_ERR = ['']


def call(url, tries=3, hdr=None):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'realtyboard/1.0', **(hdr or {})})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            body = ''
            if hasattr(e, 'read'):
                try:
                    body = ' ' + e.read().decode('utf-8', 'replace')[:200]
                except Exception:
                    pass
            LAST_ERR[0] = f'{type(e).__name__}: {str(e)[:120]}{body}'
            if getattr(e, 'code', 0) in (401, 403):
                return None
            time.sleep(1.5 * (i + 1))
    return None


def by_parcel(gu, dong, jibun):
    q = urllib.parse.urlencode({'service': 'address', 'request': 'getcoord', 'version': '2.0', 'crs': 'epsg:4326',
                                'address': f'서울특별시 {gu} {dong} {jibun}', 'refine': 'true', 'simple': 'false',
                                'format': 'json', 'type': 'parcel', 'key': KEY})
    j = call('https://api.vworld.kr/req/address?' + q)
    r = (j or {}).get('response', {})
    if r.get('status') == 'OK':
        p = r['result']['point']
        return [round(float(p['x']), 6), round(float(p['y']), 6), 'p']
    if r.get('status') == 'ERROR':
        raise RuntimeError(f"지오코더 오류: {r.get('error', {}).get('text', '')}")
    return None


def kakao(path, q):
    j = call('https://dapi.kakao.com/v2/local/search/' + path + '?' + urllib.parse.urlencode(q), hdr={'Authorization': 'KakaoAK ' + KKEY})
    if j is None and ('HTTP Error 401' in LAST_ERR[0] or 'HTTP Error 403' in LAST_ERR[0]):
        raise RuntimeError(f'카카오 키 오류({LAST_ERR[0]}) — REST API 키·카카오맵 사용 설정 확인')
    return (j or {}).get('documents', [])


def k_parcel(gu, dong, jibun):
    for d in kakao('address.json', {'query': f'서울특별시 {gu} {dong} {jibun}', 'analyze_type': 'exact', 'size': 3}):
        a = d.get('address') or {}
        if a.get('region_2depth_name') == gu and dong in (a.get('region_3depth_name') or ''):
            return [round(float(d['x']), 6), round(float(d['y']), 6), 'p']
    return None


def k_search(gu, dong, name):
    if not name:
        return None
    for d in kakao('keyword.json', {'query': f'{gu} {dong} {name}', 'size': 5}):
        if gu in (d.get('address_name') or '') and dong in (d.get('address_name') or ''):
            return [round(float(d['x']), 6), round(float(d['y']), 6), 's']
    return None


def by_search(gu, dong, name):
    if not name:
        return None
    q = urllib.parse.urlencode({'service': 'search', 'request': 'search', 'version': '2.0', 'crs': 'EPSG:4326', 'size': '5',
                                'page': '1', 'query': f'{gu} {dong} {name}', 'type': 'place', 'format': 'json', 'key': KEY})
    j = call('https://api.vworld.kr/req/search?' + q)
    r = (j or {}).get('response', {})
    if r.get('status') != 'OK':
        return None
    for it in r.get('result', {}).get('items', []):
        addr = (it.get('address') or {}).get('parcel', '') + ' ' + (it.get('address') or {}).get('road', '')
        if gu in addr and dong in addr:
            p = it['point']
            return [round(float(p['x']), 6), round(float(p['y']), 6), 's']
    return None


def main():
    if not (KKEY or KEY):
        print('KAKAO_KEY·VWORLD_KEY 없음 — 건너뜀'); return
    P, SR = (k_parcel, k_search) if KKEY else (by_parcel, by_search)
    print('좌표 출처:', '카카오 로컬 API' if KKEY else '브이월드', flush=True)
    SB.our_lots()   # 원자료 내려받기(없으면)
    names = {}
    for kind in ('trade', 'rent'):
        df = read_raw(kind)
        k = df['gu'] + '|' + df['dong'] + '|' + df['jibun'].astype(str)
        for lot, nm in zip(k, df['name'].astype(str)):
            if lot not in names and nm and nm != 'nan':
                names[lot] = nm
            names.setdefault(lot, '')
    G = json.load(open(OUT, encoding='utf-8')) if os.path.exists(OUT) else {}
    geo, miss = G.get('g', {}), G.get('miss', {})
    today = datetime.date.today()
    todo = [l for l in names if l not in geo and
            (l not in miss or (today - datetime.date.fromisoformat(miss[l])).days >= RETRY_DAYS)]
    if LIMIT:
        todo = todo[:LIMIT]
    print(f'단지 {len(names):,}곳 · 좌표 있음 {len(geo):,} · 이번에 찾을 곳 {len(todo):,}', flush=True)
    # 첫 호출로 키·서비스 상태·속도 확인(오류면 바로 멈춤)
    if todo:
        g, d, j = todo[0].split('|', 2)
        t1 = time.time(); r0 = P(g, d, j)
        print(f'첫 호출 {time.time() - t1:.1f}초 · 결과 {r0} · 마지막 오류 {LAST_ERR[0] or "없음"}', flush=True)

    def one(lot):
        g, d, j = lot.split('|', 2)
        try:
            return lot, (P(g, d, j) if j and j != 'nan' else None) or SR(g, d, names.get(lot))
        except RuntimeError as e:
            return lot, e

    def save():
        out = {'_meta': {'src': '카카오 로컬 API(지번 주소·단지명 검색)' if KKEY else '국토교통부 브이월드 지오코더(지번)·검색(단지명)', 'built': today.isoformat(), 'lots': len(geo)},
               'g': dict(sorted(geo.items())), 'miss': dict(sorted(miss.items()))}
        with open(OUT, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, separators=(',', ':'))

    t0, n_p, n_s, n_m, done = time.time(), 0, 0, 0, 0
    for c0 in range(0, len(todo), 200):     # 200곳씩 처리하고 저장(시간이 다 되면 멈추고 다음 실행에서 이어서)
        if time.time() - t0 > MINUTES * 60:
            break
        with ThreadPoolExecutor(WORKERS) as ex:
            for lot, res in ex.map(one, todo[c0:c0 + 200]):
                if isinstance(res, RuntimeError):
                    print(f'::error::{res}'); save(); return
                done += 1
                if res:
                    geo[lot] = res; miss.pop(lot, None)
                    n_p += res[2] == 'p'; n_s += res[2] == 's'
                else:
                    miss[lot] = today.isoformat(); n_m += 1
        save()
        print(f'  {done:,}/{len(todo):,} ({time.time() - t0:.0f}초) · 마지막 오류 {LAST_ERR[0] or "없음"}', flush=True)
    left = len(todo) - done
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'left={left}\n')
    msg = f'단지 좌표: 이번 지번 {n_p:,} · 단지명 검색 {n_s:,} · 못 찾음 {n_m:,} → 좌표 {len(geo):,}/{len(names):,}곳, 남은 곳 {left:,} ({time.time() - t0:.0f}초)'
    print(msg)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')


if __name__ == '__main__':
    main()
