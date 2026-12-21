"""임시: R-ONE 통계표 번호를 차례로 조회해 표 성격(항목·단위·지역 예)을 출력. 키는 출력하지 않음"""
import json, os, urllib.parse, urllib.request, time
KEY = os.environ['REB_KEY']
def call(path, params, tries=6):
    q = urllib.parse.urlencode({'KEY': KEY, 'Type': 'json', **params})
    req = urllib.request.Request(f'https://www.reb.or.kr/r-one/openapi/{path}?{q}', headers={'User-Agent': 'Mozilla/5.0'})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=20) as r: return json.loads(r.read().decode('utf-8'))
        except Exception:
            time.sleep(1 + i)
    return {}
for path in ['SttsApiTbl.do', 'SttsApiTblItm.do']:
    print(path, json.dumps(call(path, {'STATBL_ID': 'A_2024_00045'}), ensure_ascii=False)[:500])
for n in range(1, 700):
    tid = f'A_2024_{n:05d}'
    j = call('SttsApiTblData.do', {'STATBL_ID': tid, 'DTACYCLE_CD': 'MM', 'START_WRTTIME': '202501', 'END_WRTTIME': '202501', 'pIndex': 1, 'pSize': 300})
    rows = [x for b in (j.get('SttsApiTblData') or []) for x in b.get('row', [])]
    if not rows: continue
    r0 = rows[0]; cls = sorted({x.get('CLS_FULLNM', '') for x in rows if str(x.get('CLS_FULLNM', '')).startswith('서울')})[:8]
    print(tid, len(rows), r0.get('GRP_NM'), '|', r0.get('ITM_NM'), '|', r0.get('UI_NM'), '|', cls, flush=True)
