"""임시: R-ONE 통계표 목록에서 '실거래' 표를 찾고, 그 표의 지역 코드를 출력(키는 출력하지 않음)"""
import json, os, urllib.parse, urllib.request, time
KEY = os.environ['REB_KEY']
def call(path, params):
    q = urllib.parse.urlencode({'KEY': KEY, 'Type': 'json', **params})
    req = urllib.request.Request(f'https://www.reb.or.kr/r-one/openapi/{path}?{q}', headers={'User-Agent': 'Mozilla/5.0'})
    for i in range(10):
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            time.sleep(1 + i); err = e
    raise err
tabs = []
for page in range(1, 20):
    j = call('SttsApiTbl.do', {'pIndex': page, 'pSize': 1000})
    if page == 1: print('응답', json.dumps(j, ensure_ascii=False)[:800])
    blk = j.get('SttsApiTbl') or next((v for k, v in j.items() if isinstance(v, list)), [])
    rows = [x for b in blk for x in b.get('row', [])]
    if not rows: break
    tabs += rows
print('표 수', len(tabs))
hit = [t for t in tabs if '실거래' in json.dumps(t, ensure_ascii=False)]
for t in hit: print(json.dumps(t, ensure_ascii=False)[:400])
for t in hit:
    if '아파트' in t.get('STATBL_NM', '') and '가격지수' in t.get('STATBL_NM', ''):
        tid = t['STATBL_ID']
        j = call('SttsApiTblData.do', {'STATBL_ID': tid, 'DTACYCLE_CD': 'MM', 'START_WRTTIME': '202501', 'END_WRTTIME': '202512', 'pIndex': 1, 'pSize': 1000})
        rows = [x for b in (j.get('SttsApiTblData') or []) for x in b.get('row', [])]
        print('==', tid, t.get('STATBL_NM'), len(rows))
        seen = {}
        for r in rows: seen.setdefault((r.get('CLS_ID'), r.get('CLS_FULLNM'), r.get('ITM_ID'), r.get('ITM_NM')), r.get('WRTTIME_IDTFR_ID'))
        for k, v in list(seen.items())[:80]: print(k, v)
