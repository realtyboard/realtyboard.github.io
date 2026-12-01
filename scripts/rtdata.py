"""실거래 데이터 저장 형식(연도별 JSON, 열 단위·사전 인코딩) 읽기/쓰기 공용 함수"""
import csv, json, os, glob

KIND = '상업업무용'
SOURCE = '공공데이터포털 국토교통부 상업업무용 부동산 매매 실거래가 자료(API)'
DICT = ['ptype', 'gu', 'dong', 'zone', 'use', 'buyer', 'seller', 'deal', 'built', 'floor']
RAW = ['jibun', 'bldg', 'land', 'amt', 'date', 'share', 'cancel']
SORT = lambda x: (x['date'], x['gu'], x['dong'], x['jibun'], x['amt'], str(x['bldg']), str(x['land']), x['floor'], x['ptype'])


def num(s):
    s = (s or '').replace(',', '').strip()
    try:
        v = float(s)
        return int(v) if v == int(v) else v
    except ValueError:
        return None


def rec(ptype, gu, dong, jibun, zone, use, bldg, land, amt, floor, buyer, seller, ym, day, share, built, cancel, deal):
    cv = (cancel or '').strip()
    return dict(ptype=ptype.strip(), gu=gu.strip(), dong=dong.strip(), jibun=jibun.strip(), zone=zone.strip(), use=use.strip(),
                bldg=num(bldg), land=num(land), amt=num(amt), floor=floor.strip(), buyer=buyer.strip(), seller=seller.strip(),
                date=int(ym + day.strip().zfill(2)), share=1 if '지분' in (share or '') else 0, built=built.strip(),
                cancel=1 if cv and cv != '-' else 0, deal=deal.strip())


def from_csv(path):
    rows = list(csv.reader(open(path, encoding='utf-8-sig')))
    ix = {n: i for i, n in enumerate(rows[0])}
    out = []
    for r in rows[1:]:
        p = r[ix['시군구']].split()
        ym = r[ix['계약년월']].strip()
        if len(ym) != 6 or num(r[ix['거래금액(만원)']]) is None:
            continue
        out.append(rec(r[ix['유형']], p[1] if len(p) > 1 else '', ' '.join(p[2:]), r[ix['지번']], r[ix['용도지역']], r[ix['건축물주용도']],
                       r[ix['전용/연면적(㎡)']], r[ix['대지면적(㎡)']], r[ix['거래금액(만원)']], r[ix['층']], r[ix['매수자']], r[ix['매도자']],
                       ym, r[ix['계약일']], r[ix['지분구분']], r[ix['건축년도']], r[ix['해제사유발생일']], r[ix['거래유형']]))
    return out


def load(datadir):
    man = json.load(open(os.path.join(datadir, 'manifest.json'), encoding='utf-8'))
    out = []
    for name in man['parts']:
        P = json.load(open(os.path.join(datadir, name), encoding='utf-8'))
        D, C = P['dict'], P['cols']
        for i in range(P['n']):
            x = {k: D[k][C[k][i]] for k in DICT}
            x.update({k: C[k][i] for k in RAW})
            out.append(x)
    return man, out


def save(datadir, recs, collected, updated_at):
    os.makedirs(datadir, exist_ok=True)
    recs = sorted(recs, key=SORT)
    years = sorted({x['date'] // 10000 for x in recs})
    parts = []
    for y in years:
        sub = [x for x in recs if x['date'] // 10000 == y]
        dicts, cols = {}, {}
        for k in DICT:
            vals = sorted({x[k] for x in sub})
            m = {v: i for i, v in enumerate(vals)}
            dicts[k], cols[k] = vals, [m[x[k]] for x in sub]
        for k in RAW:
            cols[k] = [x[k] for x in sub]
        name = f'part_{y}.json'
        with open(os.path.join(datadir, name), 'w', encoding='utf-8') as f:
            json.dump({'n': len(sub), 'dict': dicts, 'cols': cols}, f, ensure_ascii=False, separators=(',', ':'))
        parts.append(name)
    for old in glob.glob(os.path.join(datadir, 'part_*.json')):
        if os.path.basename(old) not in parts:
            os.remove(old)
    dates = [x['date'] for x in recs]
    man = {'kind': KIND, 'source': SOURCE, 'collected': collected, 'updated_at': updated_at, 'auto': True,
           'from': min(dates), 'to': max(dates), 'n': len(recs), 'parts': parts[::-1]}
    with open(os.path.join(datadir, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    return man
