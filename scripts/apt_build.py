"""아파트 원자료(raw_apt) → 사이트 집계 파일 (site/apt/data, site/lux/data)

기간(조회·비교)은 실행일 기준으로 자동 계산합니다.
- 기준월(cm): 신고기한(30일)이 지난 마지막 달
- T{연도}: 각 연도 1월~기준월의 월 (동기 비교), Y{연도}: 연간(올해는 최신 달까지)
- L3/P3/PY3/L12/P12: 기준월까지 최근 3개월·직전 3개월·전년 같은 3개월·최근 12개월·이전 12개월
"""
import os, sys, json, datetime
import numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(__file__))
from apt_common import *

OUT_APT = os.path.join(ROOT, 'site', 'apt', 'data')
OUT_LUX = os.path.join(ROOT, 'site', 'lux', 'data')
PY = 3.3058
REGION = {'종로구': '도심권', '중구': '도심권', '용산구': '도심권',
          '성동구': '동북권', '광진구': '동북권', '동대문구': '동북권', '중랑구': '동북권', '성북구': '동북권', '강북구': '동북권', '도봉구': '동북권', '노원구': '동북권',
          '은평구': '서북권', '서대문구': '서북권', '마포구': '서북권',
          '양천구': '서남권', '강서구': '서남권', '구로구': '서남권', '금천구': '서남권', '영등포구': '서남권', '동작구': '서남권', '관악구': '서남권',
          '서초구': '동남권', '강남구': '동남권', '송파구': '동남권', '강동구': '동남권'}
MKT = {'강남구': '강남3구', '서초구': '강남3구', '송파구': '강남3구', '마포구': '마용성', '용산구': '마용성', '성동구': '마용성',
       '노원구': '노도강', '도봉구': '노도강', '강북구': '노도강', '금천구': '금관구', '관악구': '금관구', '구로구': '금관구'}
GU = ['강남구', '서초구', '송파구', '강동구', '마포구', '용산구', '성동구', '광진구', '종로구', '중구', '동대문구', '중랑구', '성북구', '강북구', '도봉구', '노원구',
      '은평구', '서대문구', '양천구', '강서구', '구로구', '금천구', '영등포구', '동작구', '관악구']
AREA_BINS = [0, 60, 85, 102, 135, 1e9]; AREA_LB = ['60㎡ 이하', '60~85㎡', '85~102㎡', '102~135㎡', '135㎡ 초과']
PRICE_BINS = [0, 60000, 90000, 150000, 250000, 500000, 1e12]; PRICE_LB = ['6억 이하', '6~9억', '9~15억', '15~25억', '25~50억', '50억 초과']
AGE_BINS = [-100, 5, 10, 20, 30, 1000]; AGE_LB = ['5년 이내', '6~10년', '11~20년', '21~30년', '30년 초과']
BANDS = ['전체'] + AREA_LB
PBANDS = {'6억 이하': (0, 60000), '6~9억': (60000, 90000), '9~15억': (90000, 150000), '15~25억': (150000, 250000), '25~50억': (250000, 500000),
          '50억 초과': (500000, 1e12), '15억 초과': (150000, 1e12), '25억 초과': (250000, 1e12)}


def ri(x):
    return None if x is None or pd.isna(x) else int(round(float(x)))


def r1(x):
    return None if x is None or pd.isna(x) else round(float(x), 1)


def dump(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))


# ---------------- 원자료 준비 ----------------
def prep(df):
    df['년'] = df['d'] // 10000
    df['월'] = (df['d'] // 100) % 100
    df['ym'] = df['d'] // 100
    df['구'] = df['gu']; df['법정동'] = df['dong']; df['지번'] = df['jibun']; df['아파트명'] = df['name']; df['층'] = df['floor']; df['건축년도'] = df['built']
    df['전용면적'] = pd.to_numeric(df['area'], errors='coerce')
    df = df[df['구'].isin(GU) & df['전용면적'].notna() & (df['전용면적'] > 0)].copy()
    df['권역'] = df['구'].map(REGION); df['시장구분'] = df['구'].map(MKT).fillna('기타')
    df['lot'] = df['구'] + '|' + df['법정동'] + '|' + df['지번']
    df['면적대'] = pd.cut(df['전용면적'], AREA_BINS, labels=AREA_LB, right=True)
    df['연식'] = df['년'] - pd.to_numeric(df['건축년도'], errors='coerce')
    df['연식대'] = pd.cut(df['연식'], AGE_BINS, labels=AGE_LB, right=True)
    df['국평'] = (df['전용면적'] >= 82) & (df['전용면적'] < 86)
    df['계약일자'] = pd.to_datetime(df['d'].astype(str), format='%Y%m%d', errors='coerce').dt.date
    return df


def load():
    s = prep(read_raw('trade'))
    s['해제'] = s['cancel'] == 'O'
    s['가격'] = pd.to_numeric(s['price'], errors='coerce')
    s = s[s['가격'].notna() & (s['가격'] > 0)]
    s['평당가'] = s['가격'] / (s['전용면적'] / PY)
    s['가격대'] = pd.cut(s['가격'], PRICE_BINS, labels=PRICE_LB, right=True)
    s['거래유형'] = s['deal']; s['매수자구분'] = s['buyer']; s['매도자구분'] = s['seller']
    S = s[~s['해제']].copy()
    r = prep(read_raw('rent'))
    r['보증금'] = pd.to_numeric(r['dep'], errors='coerce').fillna(0)
    r['월세'] = pd.to_numeric(r['rent'], errors='coerce').fillna(0)
    r['종전계약보증금'] = pd.to_numeric(r['pdep'], errors='coerce')
    r['종전계약월세'] = pd.to_numeric(r['prent'], errors='coerce')
    r['계약구분'] = r['ctype']; r['갱신요구권사용'] = r['rr']
    r = r[~((r['보증금'] <= 0) & (r['월세'] <= 0))].copy()
    r['유형'] = np.where(r['월세'] > 0, '월세', '전세')
    r['평당보증금'] = r['보증금'] / (r['전용면적'] / PY)
    return s, S, r


def periods(S, r):
    today = now_kst()
    last_ym = int(max(S['ym'].max(), r['ym'].max()))
    cm = min(complete_month(today), last_ym)
    years = sorted(int(y) for y in S['년'].unique())
    cur = last_ym // 100
    P = {}
    for y in years:
        P[f'Y{y}'] = (y * 100 + 1, last_ym if y == cur else y * 100 + 12)
        if y <= cm // 100:
            P[f'T{y}'] = (y * 100 + 1, y * 100 + cm % 100)
    P['L3'] = (add_month(cm, -2), cm); P['P3'] = (add_month(cm, -5), add_month(cm, -3)); P['PY3'] = (add_month(cm, -14), add_month(cm, -12))
    P['L12'] = (add_month(cm, -11), cm); P['P12'] = (add_month(cm, -23), add_month(cm, -12))
    return P, cm, last_ym, years


# ---------------- 집계 ----------------
def monthly(S, s, r, months, level_col, regions, bands=True, lite=False):
    MI = {m: i for i, m in enumerate(months)}
    out = {}
    for b in (BANDS if bands else ['전체']):
        Sb = S if b == '전체' else S[S['면적대'] == b]; rb = r if b == '전체' else r[r['면적대'] == b]; sb = s if b == '전체' else s[s['면적대'] == b]
        g = Sb.groupby([level_col, 'ym']); jj = rb[rb['유형'] == '전세'].groupby([level_col, 'ym']); ww = rb[rb['유형'] == '월세'].groupby([level_col, 'ym'])
        A = {'sn': g.size(), 'sp': g['가격'].median(), 'sq': g['평당가'].median(), 'jn': jj.size(), 'jp': jj['보증금'].median(), 'jq': jj['평당보증금'].median(),
             'wn': ww.size(), 'wr': ww['월세'].median()}
        if not lite:
            A.update({'ss': g['가격'].sum() / 1e4, 'wd': ww['보증금'].median(), 'cn': sb[sb['해제']].groupby([level_col, 'ym']).size()})
        for k, ser in A.items():
            sub = ser.reset_index()
            sub.columns = ['reg', 'ym', 'v']
            for reg, grp in sub.groupby('reg'):
                if reg not in regions:
                    continue
                arr = out.setdefault(reg, {}).setdefault(b, {}).setdefault(k, [0 if k in ('sn', 'jn', 'wn', 'cn') else None] * len(months))
                for ym, v in zip(grp['ym'], grp['v']):
                    if ym in MI:
                        arr[MI[ym]] = (r1(v) if k == 'wr' else ri(v))
        for reg in regions:
            d = out.setdefault(reg, {}).setdefault(b, {})
            for k in A:
                d.setdefault(k, [0 if k in ('sn', 'jn', 'wn', 'cn') else None] * len(months))
    return out


def period_stats(S, s, r, P, level_col, regions, bands):
    out = {}
    for pk, (a, b_) in P.items():
        Sp = S[(S['ym'] >= a) & (S['ym'] <= b_)]; rp = r[(r['ym'] >= a) & (r['ym'] <= b_)]; sp_ = s[(s['ym'] >= a) & (s['ym'] <= b_)]
        for b in bands:
            Sb = Sp if b == '전체' else Sp[Sp['면적대'] == b]; rb = rp if b == '전체' else rp[rp['면적대'] == b]; sb = sp_ if b == '전체' else sp_[sp_['면적대'] == b]
            g = Sb.groupby(level_col); jb = rb[rb['유형'] == '전세']; wb_ = rb[rb['유형'] == '월세']; jj = jb.groupby(level_col); ww = wb_.groupby(level_col)
            cols = {'sn': g.size(), 'ss': g['가격'].sum() / 1e4, 'sp': g['가격'].median(), 'sq': g['평당가'].median(), 'smax': g['가격'].max(),
                    'cn': sb[sb['해제']].groupby(level_col).size(), 'jn': jj.size(), 'jp': jj['보증금'].median(), 'jq': jj['평당보증금'].median(),
                    'wn': ww.size(), 'wr': ww['월세'].median(), 'wd': ww['보증금'].median(),
                    'corp': Sb[Sb['매수자구분'] != ''].groupby(level_col)['매수자구분'].apply(lambda v: (v == '법인').mean()),
                    'dir': Sb[Sb['거래유형'] != ''].groupby(level_col)['거래유형'].apply(lambda v: (v == '직거래').mean())}
            if b == '전체':
                pbc = Sb.groupby([level_col, '가격대'], observed=True).size().unstack(fill_value=0).reindex(columns=PRICE_LB, fill_value=0)
                agc = Sb.groupby([level_col, '면적대'], observed=True).size().unstack(fill_value=0).reindex(columns=AREA_LB, fill_value=0)
                ac = Sb.groupby([level_col, '연식대'], observed=True).size().unstack(fill_value=0).reindex(columns=AGE_LB, fill_value=0)
                a1 = Sb.groupby([level_col, 'lot'])['평당가'].agg(['median', 'size']); c1 = jb.groupby([level_col, 'lot'])['평당보증금'].agg(['median', 'size'])
                m_ = a1.add_suffix('_s').join(c1.add_suffix('_j'), how='inner'); m_ = m_[(m_['size_s'] >= 3) & (m_['size_j'] >= 3)]
                jr = (m_['median_j'] / m_['median_s']).groupby(level=0).median(); jrn = m_.groupby(level=0).size()
                R = rb[rb['계약구분'].isin(['신규', '갱신'])]
                rg = R.groupby(level_col)['계약구분'].apply(lambda v: (v == '갱신').mean())
                G = R[(R['계약구분'] == '갱신') & (R['월세'] == 0) & (R['종전계약월세'].fillna(0) == 0) & (R['종전계약보증금'] > 0)]
                gd = pd.DataFrame({'k': G[level_col], 'c': G['보증금'] / G['종전계약보증금'] - 1})
                gdec = gd.groupby('k')['c'].apply(lambda v: (v < -1e-9).mean()); gup5 = gd.groupby('k')['c'].apply(lambda v: (v > 0.05 + 1e-9).mean())
                gmed = gd.groupby('k')['c'].median(); gn = gd.groupby('k').size()
                rq = R[R['계약구분'] == '갱신'].groupby(level_col)['갱신요구권사용'].apply(lambda v: (v == '사용').mean())
            for reg in regions:
                d = out.setdefault(reg, {}).setdefault(b, {}).setdefault(pk, {})
                for k, ser in cols.items():
                    v = ser.get(reg, np.nan)
                    if pd.isna(v):
                        d[k] = 0 if k in ('sn', 'jn', 'wn', 'cn') else None
                    elif k in ('corp', 'dir'):
                        d[k] = round(float(v), 4)
                    elif k == 'wr':
                        d[k] = r1(v)
                    else:
                        d[k] = ri(v)
                if b == '전체':
                    d['pb'] = [int(x) for x in pbc.loc[reg]] if reg in pbc.index else [0] * 6
                    d['ab'] = [int(x) for x in agc.loc[reg]] if reg in agc.index else [0] * 5
                    d['ag'] = [int(x) for x in ac.loc[reg]] if reg in ac.index else [0] * 5
                    for k, ser in [('jr', jr), ('rg', rg), ('rdec', gdec), ('rup5', gup5), ('rmed', gmed), ('rq', rq)]:
                        v = ser.get(reg, np.nan); d[k] = None if pd.isna(v) else round(float(v), 4)
                    d['jrn'] = int(jrn.get(reg, 0)); d['rn'] = int(gn.get(reg, 0))
    return out


def build_apt(s, S, r, P, cm, last_ym, years):
    months = sorted(set(S['ym']) | set(r['ym']))
    S['구분'] = '서울'; s['구분'] = '서울'; r['구분'] = '서울'
    S['gd'] = S['구'] + '|' + S['법정동']; s['gd'] = s['구'] + '|' + s['법정동']; r['gd'] = r['구'] + '|' + r['법정동']
    M = {**monthly(S, s, r, months, '구분', ['서울']), **monthly(S, s, r, months, '구', GU)}
    Pst = {**period_stats(S, s, r, P, '구분', ['서울'], BANDS), **period_stats(S, s, r, P, '구', GU, BANDS)}
    dongs = sorted(set(S['gd']) | set(r['gd']))
    Md = monthly(S, s, r, months, 'gd', set(dongs), bands=False, lite=True)
    Pd = period_stats(S, s, r, P, 'gd', dongs, ['전체'])
    for dg in Pd.values():
        for d in dg['전체'].values():
            for k in ['pb', 'ab', 'ag', 'rdec', 'rup5', 'rmed', 'rq', 'corp', 'dir', 'wd', 'rg']:
                d.pop(k, None)
    recent_from = add_month(cm, -2)
    REC = S[S['ym'] >= recent_from].sort_values('계약일자', ascending=False)
    meta = {'built_at': now_kst().strftime('%Y-%m-%d %H:%M'), 'from': int(S['d'].min()), 'to': int(max(S['d'].max(), r['d'].max())), 'cm': cm, 'last_ym': last_ym,
            'years': years, 'periods': {k: list(v) for k, v in P.items()}, 'recent_from': recent_from * 100 + 1,
            'counts': {'sale_raw': int(len(s)), 'sale_cancel': int(s['해제'].sum()), 'sale_valid': int(len(S)), 'rent': int(len(r)),
                       'jeonse': int((r['유형'] == '전세').sum()), 'wolse': int((r['유형'] == '월세').sum())}}
    dump({'meta': meta, 'macro': load_macro(), 'months': months, 'gus': GU, 'bands': BANDS, 'M': M, 'P': Pst}, os.path.join(OUT_APT, 'site_core.json'))
    dump({'dongs': dongs, 'Md': Md, 'Pd': Pd}, os.path.join(OUT_APT, 'site_dong.json'))
    dump({'rows': [[str(a.계약일자), a.구, a.법정동, a.지번, a.아파트명, round(float(a.전용면적), 2), a.층, a.건축년도, int(a.가격), a.거래유형, a.매수자구분] for a in REC.itertuples()],
          'cancel': int(s[(s['ym'] >= recent_from) & s['해제']].shape[0])}, os.path.join(OUT_APT, 'site_recent.json'))
    # 금액대
    PP, MP = {}, {}
    MI = {m: i for i, m in enumerate(months)}
    for bn, (lo, hi) in PBANDS.items():
        Sb = S[(S['가격'] > lo) & (S['가격'] <= hi)]; sb = s[(s['가격'] > lo) & (s['가격'] <= hi) & (s['해제'])]
        for lvl, regs in [('구분', ['서울']), ('구', GU)]:
            for pk, (a, b) in P.items():
                X = Sb[(Sb['ym'] >= a) & (Sb['ym'] <= b)]; g = X.groupby(lvl)
                cn = sb[(sb['ym'] >= a) & (sb['ym'] <= b)].groupby(lvl).size()
                A = pd.DataFrame({'sn': g.size(), 'ss': g['가격'].sum() / 1e4, 'sp': g['가격'].median(), 'sq': g['평당가'].median(), 'smax': g['가격'].max()})
                for reg in regs:
                    d = {'sn': 0, 'ss': 0, 'sp': None, 'sq': None, 'smax': None}
                    if reg in A.index:
                        d = {k: (ri(v) if k != 'sn' else int(v)) for k, v in A.loc[reg].items()}
                    d['cn'] = int(cn.get(reg, 0))
                    PP.setdefault(reg, {}).setdefault(bn, {})[pk] = d
            g = Sb.groupby([lvl, 'ym'])
            A = {'sn': g.size(), 'sp': g['가격'].median(), 'sq': g['평당가'].median()}
            for reg in regs:
                o = {}
                for k, ser in A.items():
                    arr = [0 if k == 'sn' else None] * len(months)
                    if reg in ser.index.get_level_values(0):
                        for m, v in ser.loc[reg].items():
                            arr[MI[m]] = int(v) if k == 'sn' else ri(v)
                    o[k] = arr
                MP.setdefault(reg, {})[bn] = o
    dump({'bands': list(PBANDS), 'PP': PP, 'MP': MP}, os.path.join(OUT_APT, 'site_price.json'))
    # 단지·평형
    tot = pd.concat([S.groupby('lot').size().rename('sn'), r.groupby('lot').size().rename('rn')], axis=1).fillna(0)
    keep = set(tot.index)  # 모든 단지(거래 1건 이상) — 단지 카드에서 어느 단지를 눌러도 상세가 열리도록
    SS = S[S['lot'].isin(keep)].copy(); RR = r[r['lot'].isin(keep)].copy()
    SS['평형'] = np.floor(SS['전용면적']).astype(int); RR['평형'] = np.floor(RR['전용면적']).astype(int)
    name = pd.concat([SS[['lot', '아파트명']], RR[['lot', '아파트명']]]).groupby('lot')['아파트명'].agg(lambda v: v.value_counts().index[0])
    built = pd.concat([SS[['lot', '건축년도']], RR[['lot', '건축년도']]]).groupby('lot')['건축년도'].agg(lambda v: v.value_counts().index[0])
    k = ['lot', '평형', '년']
    a = SS.groupby(k).agg(sn=('가격', 'size'), sp=('가격', 'median'), smax=('가격', 'max'))
    JJ = RR[RR['유형'] == '전세'].groupby(k).agg(jn=('보증금', 'size'), jp=('보증금', 'median'))
    WW = RR[RR['유형'] == '월세'].groupby(k).agg(wn=('월세', 'size'), wr=('월세', 'median'), wd=('보증금', 'median'))
    T = a.join(JJ, how='outer').join(WW, how='outer')
    area = pd.concat([SS[['lot', '평형', '전용면적']], RR[['lot', '평형', '전용면적']]]).groupby(['lot', '평형'])['전용면적'].agg(['min', 'max'])
    SSs = SS.sort_values('계약일자')
    mx = SSs.loc[SSs.groupby(['lot', '평형'])['가격'].idxmax()].set_index(['lot', '평형'])
    lastd = {}
    for row in SSs.groupby(['lot', '평형']).tail(3).itertuples():
        lastd.setdefault((row.lot, row.평형), []).append([str(row.계약일자), int(row.가격), str(row.층)])
    det = {g: {} for g in GU}; idx = []
    for (lot, py), grp in T.groupby(level=[0, 1]):
        yrs = {}
        for (_, _, y), x in grp.iterrows():
            yrs[int(y)] = [ri(x.sn) or 0, ri(x.sp), ri(x.smax), ri(x.jn) or 0, ri(x.jp), ri(x.wn) or 0, r1(x.wr), ri(x.wd)]
        m = mx.loc[(lot, py)] if (lot, py) in mx.index else None
        rec = [int(py), round(float(area.loc[(lot, py), 'min']), 2), round(float(area.loc[(lot, py), 'max']), 2), yrs,
               [int(m['가격']), str(m['계약일자']), str(m['층'])] if m is not None else None, lastd.get((lot, py), [])[::-1]]
        det[lot.split('|')[0]].setdefault(lot, []).append(rec)
    win = add_month(cm, -23)
    rs24 = SS[SS['ym'] >= win].groupby('lot').size()
    for gi, g in enumerate(GU):
        for lot, types in det[g].items():
            idx.append([lot, name[lot], built[lot], gi, int(rs24.get(lot, 0)), len(types)])
        dump(det[g], os.path.join(OUT_APT, f'lots_g{gi:02d}.json'))
    dump(idx, os.path.join(OUT_APT, 'lots_idx.json'))
    print(f'아파트 사이트 집계 완료: 기준월 {cm}, 단지 {len(idx):,}')
    return meta


D0 = pd.Timestamp('2019-01-01')


def num(v):
    v = float(v)
    return int(v) if v.is_integer() else round(v, 1)


def build_trades(S, r):
    """아파트 탭 단지 카드·직전 최고가 표용 개별 거래(구별). 일자 = 2019-01-01부터 경과일.
    tr_s: [일, 거래금액, 층, 직거래, 전용 소수부(0.01㎡)]  tr_j: [일, 보증금, 층]  tr_w: [일, 월세, 보증금, 층]"""
    def prep2(df):
        df = df.copy()
        df['dn'] = (pd.to_datetime(df['d'].astype(str), format='%Y%m%d') - D0).dt.days.astype(int)
        df['fn'] = pd.to_numeric(df['층'], errors='coerce').fillna(0).astype(int)
        df['py'] = np.floor(df['전용면적']).astype(int)
        return df.sort_values('dn')
    S2 = prep2(S); R2 = prep2(r)
    S2['z'] = (S2['거래유형'] == '직거래').astype(int)
    S2['af'] = ((S2['전용면적'] - S2['py']) * 100).round().astype(int).clip(0, 99)
    name = pd.concat([S2[['lot', '아파트명']], R2[['lot', '아파트명']]]).groupby('lot')['아파트명'].agg(lambda v: v.value_counts().index[0])
    built = pd.concat([S2[['lot', '건축년도']], R2[['lot', '건축년도']]]).groupby('lot')['건축년도'].agg(lambda v: v.value_counts().index[0])
    kinds = {'s': (S2, lambda x: np.column_stack([x.dn, x['가격'].astype('int64'), x.fn, x.z, x.af]).tolist()),
             'j': (R2[R2['유형'] == '전세'], lambda x: np.column_stack([x.dn, x['보증금'].astype('int64'), x.fn]).tolist()),
             'w': (R2[R2['유형'] == '월세'], lambda x: [[int(a), num(b), int(c), int(d)] for a, b, c, d in zip(x.dn, x['월세'], x['보증금'], x.fn)])}
    size = 0
    for kind, (df, enc) in kinds.items():
        for gi, g in enumerate(GU):
            part = df[df['구'] == g]
            t = {}
            for (lot, py), x in part.groupby(['lot', 'py']):
                t.setdefault(lot, {})[int(py)] = enc(x)
            n = {lot: [name[lot], str(built[lot])] for lot in t}
            path = os.path.join(OUT_APT, f'tr_{kind}_g{gi:02d}.json')
            dump({'n': n, 't': t}, path)
            size += os.path.getsize(path)
    print(f'개별 거래 파일 {size / 1e6:.1f}MB')


def build_lux(S, r, meta):
    S = S.copy(); r = r.copy()
    S['평형'] = np.floor(S['전용면적']).astype(int); r['평형'] = np.floor(r['전용면적']).astype(int)
    mx = S.groupby(['lot', '평형'])['가격'].max(); LOTS = set(mx[mx >= 200000].index.get_level_values(0))
    S2 = S[S['lot'].isin(LOTS)].sort_values('계약일자'); R2 = r[r['lot'].isin(LOTS)]
    types = sorted(set(zip(S2['lot'], S2['평형'])))
    name = pd.concat([S[['lot', '아파트명']], r[['lot', '아파트명']]]).groupby('lot')['아파트명'].agg(lambda v: v.value_counts().index[0])
    built = pd.concat([S[['lot', '건축년도']], r[['lot', '건축년도']]]).groupby('lot')['건축년도'].agg(lambda v: v.value_counts().index[0])
    area = pd.concat([S2[['lot', '평형', '전용면적']], R2[['lot', '평형', '전용면적']]]).groupby(['lot', '평형'])['전용면적'].agg(['min', 'max'])
    fl = lambda f: int(f) if str(f).lstrip('-').isdigit() else 0
    TR = {k: [[int(str(d).replace('-', '')), int(p), fl(f), 1 if z == '직거래' else 0] for d, p, f, z in zip(g['계약일자'], g['가격'], g['층'], g['거래유형'])]
          for k, g in S2.groupby(['lot', '평형'])}
    sale = [[lot, name[lot], built[lot], int(py), round(float(area.loc[(lot, py), 'min']), 2), round(float(area.loc[(lot, py), 'max']), 2), TR[(lot, py)]] for lot, py in types]
    lm = dict(meta, lux={'lots': len(LOTS), 'types': len(types), 'trades': int(sum(len(x[6]) for x in sale))})
    dump({'meta': lm, 'types': sale}, os.path.join(OUT_LUX, 'lux_sale.json'))
    rent = {}
    for (lot, py), g in R2.groupby(['lot', '평형']):
        if (lot, py) not in TR:
            continue
        jj = g[g['유형'] == '전세']; ww = g[g['유형'] == '월세']
        gi = GU.index(lot.split('|')[0])
        rent.setdefault(gi, {})[f'{lot}#{py}'] = [sorted([[int(d), int(round(v)), fl(f)] for d, v, f in zip(jj['d'], jj['보증금'], jj['층'])]),
                                                    sorted([[int(d), num(a), int(round(b)), fl(f)] for d, a, b, f in zip(ww['d'], ww['월세'], ww['보증금'], ww['층'])])]
    for gi in range(len(GU)):
        dump(rent.get(gi, {}), os.path.join(OUT_LUX, f'lux_rent_g{gi:02d}.json'))
    print(f'고가 아파트 집계 완료: 단지 {len(LOTS):,}, 타입 {len(types):,}')


def build_bldg():
    """건축물대장 기본정보(data/bldg.json, apt_bldg.py가 채움) → 화면용 축약본"""
    src = os.path.join(ROOT, 'data', 'bldg.json')
    B = json.load(open(src, encoding='utf-8')) if os.path.exists(src) else {}
    tsrc = os.path.join(ROOT, 'data', 'bldg_types.json')   # 서울시 전유공유면적표 집계(seoul_expos.py)
    TY = json.load(open(tsrc, encoding='utf-8')) if os.path.exists(tsrc) else {}
    TY.pop('_meta', None)
    out = {k: [v.get('u', ''), v.get('h', 0), v.get('dc', 0), v.get('fl', 0), v.get('pk', 0), v.get('vr', 0), TY.get(k) or v.get('ty')] for k, v in B.items() if v.get('s') == 'y'}
    dump(out, os.path.join(OUT_APT, 'bldg.json'))
    print(f'단지 기본정보 {len(out):,}곳 (타입별 세대수 {sum(1 for v in out.values() if v[6]):,}곳)')


def main():
    s, S, r = load()
    P, cm, last_ym, years = periods(S, r)
    meta = build_apt(s, S, r, P, cm, last_ym, years)
    build_trades(S, r)
    build_lux(S, r, meta)
    build_bldg()


if __name__ == '__main__':
    main()
