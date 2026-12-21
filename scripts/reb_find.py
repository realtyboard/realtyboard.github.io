"""임시: R-ONE 통계표 목록에서 '실거래' 표 이름·번호를 출력(키는 출력하지 않음)"""
import json, os, urllib.parse, urllib.request, time
KEY = ''.join(ch for ch in os.environ.get('REB_KEY', '') if ch.isascii() and ch.isalnum())
def call(path, params, tries=6):
    q = urllib.parse.urlencode({'KEY': KEY, 'Type': 'json', **params})
    req = urllib.request.Request(f'https://www.reb.or.kr/r-one/openapi/{path}?{q}', headers={'User-Agent': 'Mozilla/5.0'})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode('utf-8'))
        except Exception:
            time.sleep(1 + i)
    return {}
tabs = []
for page in (1, 2):
    j = call('SttsApiTbl.do', {'pIndex': page, 'pSize': 500})
    tabs += [x for b in (j.get('SttsApiTbl') or []) for x in b.get('row', [])]
print('표 수', len(tabs))
for t in tabs:
    nm = t.get('STATBL_NM', '')
    if '실거래' in nm or ('A_2024_0017' <= t.get('STATBL_ID', '') <= 'A_2024_0020'):
        print('T', t.get('STATBL_ID'), nm, t.get('DTACYCLE_CD'), t.get('STAT_ID'), t.get('DATA_START_YY'), t.get('DATA_END_YY'))
