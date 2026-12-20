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
LUX_MIN = 500000   # 고가 아파트 대상: 자료 시작(2006년) 이후 이 금액(만원) 이상 매매가 1건 이상 있었던 단지
# 고가 기준 계산에서만 빼는 거래(사용자가 잘못 신고로 보인다고 확인한 것만, 2026-12-07). 자동 기준 없음. 아파트 탭 거래 기록에는 그대로 남음
LUX_NOT = {('강동구|상일동|187', 20060420, 565000),   # 주공7 65㎡ 56.5억
           ('서초구|방배동|809-26', 20061031, 650000)}  # 방배대우멤버스카운티201 112㎡ 65억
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


def _blab(lo, hi):
    lo, hi = int(lo), hi
    return f'{int(hi)}㎡ 이하' if lo == 0 else f'{lo}㎡ 초과' if hi >= 1e9 else f'{lo}~{int(hi)}㎡'


# 면적 범위 = 구간 경계(60·85·102·135㎡)로 이어진 범위. 단일 구간은 site_core, 2개 이상 이어진 범위는 site_band2(화면에서 고를 때 불러옴)
BR = {_blab(AREA_BINS[i], AREA_BINS[j + 1]): (AREA_BINS[i], AREA_BINS[j + 1]) for i in range(5) for j in range(i, 5) if not (i == 0 and j == 4)}
COMBOS = [b for b in BR if b not in AREA_LB]
assert all(b in BR for b in AREA_LB)


def bsel(df, b):
    if b == '전체':
        return df
    lo, hi = BR[b]
    return df[(df['전용면적'] > lo) & (df['전용면적'] <= hi)]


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


SPLIT = 20190101   # 개별 거래 파일 나눔 기준(이전 = tr_*_o 파일, 필요할 때만 화면이 불러옴). 집계와는 무관한 전송 단위


def split_old(s, r):
    """같은 지번에 재건축으로 새 단지가 들어선 경우 옛 단지 거래를 가려냄(지번 + 실거래 원자료 건축년도).
    - 지금 단지 건축년도: 건축물대장(data/bldg.json)에 있으면 사용승인연도, 없으면 그 지번의 가장 최근 건축년도
    - 다른 건축년도 거래 묶음은 그 묶음의 매매·전월세가 모두 지금 단지 사용승인일(대장이 없으면 지금 단지 첫 거래일) 전에
      끝났고 건축년도가 더 이르면 '옛 단지'. 기간이 겹치는 등 판단이 애매하면 한 단지로 두고 목록(AMB)에 남김
    반환: 옛 단지 (지번, 건축년도) 집합, 애매 목록"""
    src = os.path.join(ROOT, 'data', 'bldg.json')
    B = json.load(open(src, encoding='utf-8')) if os.path.exists(src) else {}
    by = pd.concat([s[['lot', '건축년도', 'd', '아파트명']], r[['lot', '건축년도', 'd', '아파트명']]])
    by['b'] = pd.to_numeric(by['건축년도'], errors='coerce')
    by = by[by['b'].notna()]
    nb = by.groupby('lot')['b'].nunique()
    OLD, AMB = set(), []
    for lot in nb[nb > 1].index:
        g = by[by['lot'] == lot]
        st = g.groupby('b').agg(n=('d', 'size'), d0=('d', 'min'), d1=('d', 'max'), nm=('아파트명', lambda v: v.value_counts().index[0]))
        desc = ' / '.join(f'{int(b)}년 {x.nm} {x.n}건 {int(x.d0)}~{int(x.d1)}' for b, x in st.iterrows())
        u = str((B.get(lot) or {}).get('u') or '')
        if len(u) == 8 and u.isdigit():
            cur, cut, how = int(u[:4]), int(u), f'대장 사용승인 {u}'
            if cur not in st.index:
                AMB.append([lot, '대장 사용승인연도와 같은 건축년도 거래 없음', how, desc]); continue
        else:
            cur = int(st.index.max()); cut, how = int(st.loc[cur, 'd0']), '대장 없음(최근 건축년도)'
        for b, x in st.iterrows():
            if b == cur:
                continue
            if b < cur and x.d1 < cut:
                OLD.add((lot, int(b)))
            else:
                AMB.append([lot, '기간 겹침' if b < cur else '지금 단지보다 늦은 건축년도', how, desc])
    return OLD, AMB


def mark_old(df, OLD):
    b = pd.to_numeric(df['건축년도'], errors='coerce')
    return pd.Series([(l, int(x)) in OLD if x == x else False for l, x in zip(df['lot'], b)], index=df.index)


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
def monthly(S, s, r, months, level_col, regions, bands=True, lite=False, blist=None):
    MI = {m: i for i, m in enumerate(months)}
    out = {}
    for b in (blist or (BANDS if bands else ['전체'])):
        Sb = bsel(S, b); rb = bsel(r, b); sb = bsel(s, b)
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
            Sb = bsel(Sp, b); rb = bsel(rp, b); sb = bsel(sp_, b)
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
    meta = {'built_at': now_kst().strftime('%Y-%m-%d %H:%M'), 'from': int(S['d'].min()), 'rfrom': int(r['d'].min()), 'split': SPLIT,
            'old': SPLITINFO, 'to': int(max(S['d'].max(), r['d'].max())), 'cm': cm, 'last_ym': last_ym,
            'years': years, 'periods': {k: list(v) for k, v in P.items()}, 'recent_from': recent_from * 100 + 1,
            'counts': {'sale_raw': int(len(s)), 'sale_cancel': int(s['해제'].sum()), 'sale_valid': int(len(S)), 'rent': int(len(r)),
                       'jeonse': int((r['유형'] == '전세').sum()), 'wolse': int((r['유형'] == '월세').sum())}}
    dump({'meta': meta, 'macro': load_macro(), 'months': months, 'gus': GU, 'bands': BANDS, 'M': M, 'P': Pst}, os.path.join(OUT_APT, 'site_core.json'))
    dump({'dongs': dongs, 'Md': Md, 'Pd': Pd}, os.path.join(OUT_APT, 'site_dong.json'))
    M2 = {**monthly(S, s, r, months, '구분', ['서울'], blist=COMBOS), **monthly(S, s, r, months, '구', GU, blist=COMBOS)}
    P2 = {**period_stats(S, s, r, P, '구분', ['서울'], COMBOS), **period_stats(S, s, r, P, '구', GU, COMBOS)}
    dump({'bands': COMBOS, 'M': M2, 'P': P2}, os.path.join(OUT_APT, 'site_band2.json'))
    dump({'rows': [[str(a.계약일자), a.구, a.법정동, a.지번, a.아파트명, round(float(a.전용면적), 2), a.층, a.건축년도, int(a.가격), a.거래유형, a.매수자구분] for a in REC.itertuples()],
          'cancel': int(s[(s['ym'] >= recent_from) & s['해제']].shape[0])}, os.path.join(OUT_APT, 'site_recent.json'))
    # 해제 거래(금액 범위 필터의 해제율 계산용): [구 번호, 계약년월, 거래금액(만원), 전용면적×100]
    # 금액 범위 집계는 화면에서 개별 거래(tr_s)로 직접 계산(사용자가 범위를 자유롭게 정함)
    X = s[s['해제']]
    GI = {g: i for i, g in enumerate(GU)}
    dump({'rows': [[GI[g], int(m), int(p), int(round(a * 100))] for g, m, p, a in zip(X['구'], X['ym'], X['가격'], X['전용면적']) if g in GI]},
         os.path.join(OUT_APT, 'site_cancel.json'))
    # 단지·평형
    tot = pd.concat([S.groupby('lot').size().rename('sn'), r.groupby('lot').size().rename('rn')], axis=1).fillna(0)
    keep = set(tot.index)  # 모든 단지(거래 1건 이상) — 단지 카드에서 어느 단지를 눌러도 상세가 열리도록
    SS = S[S['lot'].isin(keep) & ~S['old']].copy(); RR = r[r['lot'].isin(keep) & ~r['old']].copy()   # 단지별 = 지금 단지만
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


def build_agg(s, r):
    """자유 조회 기간(시작월~종료월) 집계용 거래 열 자료, 연도별 파일. 미리 계산한 기간 집계(period_stats)와 같은 정의로 화면에서 직접 셈.
    agg_s_YYYY: g 구 번호, d 법정동 번호(agg_meta.dongs), m 월, p 거래금액(만원), a 전용면적×100, y 연식(계약연도−건축년도, 없으면 -999),
                b 매수자(0 미기재·1 개인·2 법인·3 공공기관·4 기타), k 거래유형(0 미기재·1 중개 등·2 직거래), l 지번 번호(전세가율 단지 매칭), c 해제(1)
    agg_r_YYYY: g, d, m, t(0 전세·1 월세), p 보증금, w 월세, a, k 계약구분(0 미기재·1 신규·2 갱신·3 갱신+요구권), q 종전 보증금(없으면 -1), x 종전 월세 있음(1), l"""
    GI = {g: i for i, g in enumerate(GU)}
    dongs = sorted(set(s['gd']) | set(r['gd'])); DI = {d: i for i, d in enumerate(dongs)}
    LI = {l: i for i, l in enumerate(sorted(set(s['lot']) | set(r['lot'])))}
    PC = {'개인': 1, '법인': 2, '공공기관': 3, '기타': 4}
    ys, yr = [], []
    for y, g in s.groupby('년'):
        dump({'g': g['구'].map(GI).astype(int).tolist(), 'd': g['gd'].map(DI).astype(int).tolist(), 'm': g['월'].astype(int).tolist(),
              'p': g['가격'].round().astype('int64').tolist(), 'a': (g['전용면적'] * 100).round().astype(int).tolist(),
              'y': g['연식'].fillna(-999).round().astype(int).tolist(), 'b': g['매수자구분'].map(PC).fillna(0).astype(int).tolist(),
              'k': np.where(g['거래유형'].fillna('') == '', 0, np.where(g['거래유형'] == '직거래', 2, 1)).tolist(),
              'l': g['lot'].map(LI).astype(int).tolist(), 'c': g['해제'].astype(int).tolist()}, os.path.join(OUT_APT, f'agg_s_{int(y)}.json'))
        ys.append(int(y))
    for y, g in r.groupby('년'):
        ck = [1 if c == '신규' else (3 if q == '사용' else 2) if c == '갱신' else 0 for c, q in zip(g['계약구분'], g['갱신요구권사용'])]
        dump({'g': g['구'].map(GI).astype(int).tolist(), 'd': g['gd'].map(DI).astype(int).tolist(), 'm': g['월'].astype(int).tolist(),
              't': (g['유형'] == '월세').astype(int).tolist(), 'p': g['보증금'].round().astype('int64').tolist(), 'w': [num(v) for v in g['월세']],
              'a': (g['전용면적'] * 100).round().astype(int).tolist(), 'k': ck, 'q': g['종전계약보증금'].fillna(-1).round().astype('int64').tolist(),
              'x': (g['종전계약월세'].fillna(0) != 0).astype(int).tolist(), 'l': g['lot'].map(LI).astype(int).tolist()}, os.path.join(OUT_APT, f'agg_r_{int(y)}.json'))
        yr.append(int(y))
    dump({'dongs': dongs, 'ys': ys, 'yr': yr, 'bins': {'price': PRICE_BINS[1:-1], 'area': AREA_BINS[1:-1], 'age': AGE_BINS[1:-1]}}, os.path.join(OUT_APT, 'agg_meta.json'))


def build_trades(S, r):
    """아파트 탭 단지 카드·직전 최고가 표용 개별 거래(구별). 일자 = 2019-01-01부터 경과일.
    tr_s: [일, 거래금액, 층, 직거래, 전용 소수부(0.01㎡), 매수자, 매도자, 등기일 기재(1/0)] (거래 주체: 0 미기재·1 개인·2 법인·3 공공기관·4 기타)  tr_j: [일, 보증금, 층, 계약구분(0 미기재/1 신규/2 갱신/3 갱신+요구권), 종전 보증금(없으면 0)]  tr_w: [일, 월세, 보증금, 층]"""
    def prep2(df):
        df = df.copy()
        df['dn'] = (pd.to_datetime(df['d'].astype(str), format='%Y%m%d') - D0).dt.days.astype(int)
        df['fn'] = pd.to_numeric(df['층'], errors='coerce').fillna(0).astype(int)
        df['py'] = np.floor(df['전용면적']).astype(int)
        return df.sort_values('dn')
    S2 = prep2(S); R2 = prep2(r)
    S2['z'] = (S2['거래유형'] == '직거래').astype(int)
    S2['af'] = ((S2['전용면적'] - S2['py']) * 100).round().astype(int).clip(0, 99)
    PC = {'개인': 1, '법인': 2, '공공기관': 3, '기타': 4}
    S2['bc'] = S2['매수자구분'].map(PC).fillna(0).astype(int); S2['sc'] = S2['매도자구분'].map(PC).fillna(0).astype(int)
    S2['rg'] = S2['rgst'].fillna('').astype(str).str.strip().ne('').astype(int)
    R2['ck'] = [1 if c == '신규' else (3 if q == '사용' else 2) if c == '갱신' else 0 for c, q in zip(R2['계약구분'], R2['갱신요구권사용'])]
    R2['pdn'] = R2['종전계약보증금'].fillna(0).round().astype('int64')
    name = pd.concat([S2[['lot', '아파트명']], R2[['lot', '아파트명']]]).groupby('lot')['아파트명'].agg(lambda v: v.value_counts().index[0])
    built = pd.concat([S2[['lot', '건축년도']], R2[['lot', '건축년도']]]).groupby('lot')['건축년도'].agg(lambda v: v.value_counts().index[0])
    kinds = {'s': (S2, lambda x: np.column_stack([x.dn, x['가격'].astype('int64'), x.fn, x.z, x.af, x.bc, x.sc, x.rg]).tolist()),
             'j': (R2[R2['유형'] == '전세'], lambda x: np.column_stack([x.dn, x['보증금'].astype('int64'), x.fn, x.ck, x.pdn]).tolist()),
             'w': (R2[R2['유형'] == '월세'], lambda x: [[int(a), num(b), int(c), int(d)] for a, b, c, d in zip(x.dn, x['월세'], x['보증금'], x.fn)])}
    sdn = int((pd.Timestamp(str(SPLIT)) - D0).days)
    size, osize = 0, 0
    for kind, (df, enc) in kinds.items():
        for gi, g in enumerate(GU):
            part = df[df['구'] == g]
            t, to, om = {}, {}, {}
            for (lot, py), x in part.groupby(['lot', 'py']):
                a, o = x[x.dn >= sdn], x[x.dn < sdn]
                if len(a):
                    t.setdefault(lot, {})[int(py)] = enc(a)
                if len(o):
                    to.setdefault(lot, {})[int(py)] = enc(o)
                    if kind != 'w':   # 나눔 기준 이전 최고가 [금액, 일, 층] — 직전 최고가·신고가 계산에 씀(과거 파일 없이)
                        col = '가격' if kind == 's' else '보증금'
                        m = o.loc[o[col].idxmax()]
                        om.setdefault(lot, {})[int(py)] = [int(m[col]), int(m.dn), int(m.fn)]
            n = {lot: [name[lot], str(built[lot])] for lot in set(t) | set(to)}
            path = os.path.join(OUT_APT, f'tr_{kind}_g{gi:02d}.json')
            dump({'n': n, 't': t, 'om': om}, path)
            size += os.path.getsize(path)
            path = os.path.join(OUT_APT, f'tr_{kind}_o_g{gi:02d}.json')
            dump({'n': n, 't': to}, path)
            osize += os.path.getsize(path)
    print(f'개별 거래 파일 {size / 1e6:.1f}MB (과거분 {osize / 1e6:.1f}MB 따로)')


def build_lux(S, r, meta):
    S = S.copy(); r = r.copy()
    S['평형'] = np.floor(S['전용면적']).astype(int); r['평형'] = np.floor(r['전용면적']).astype(int)
    dk = pd.to_numeric(S['d'], errors='coerce')
    ok = ~pd.Series([(l, int(d) if d == d else 0, int(p)) in LUX_NOT for l, d, p in zip(S['lot'], dk, S['가격'])], index=S.index)
    mx = S[ok].groupby(['lot', '평형'])['가격'].max(); LOTS = set(mx[mx >= LUX_MIN].index.get_level_values(0))
    S2 = S[S['lot'].isin(LOTS)].sort_values('계약일자'); R2 = r[r['lot'].isin(LOTS)]
    types = sorted(set(zip(S2['lot'], S2['평형'])))
    name = pd.concat([S[['lot', '아파트명']], r[['lot', '아파트명']]]).groupby('lot')['아파트명'].agg(lambda v: v.value_counts().index[0])
    built = pd.concat([S[['lot', '건축년도']], r[['lot', '건축년도']]]).groupby('lot')['건축년도'].agg(lambda v: v.value_counts().index[0])
    area = pd.concat([S2[['lot', '평형', '전용면적']], R2[['lot', '평형', '전용면적']]]).groupby(['lot', '평형'])['전용면적'].agg(['min', 'max'])
    fl = lambda f: int(f) if str(f).lstrip('-').isdigit() else 0
    # 매매 [계약일, 거래가, 층, 직거래, 신고 전용면적, 매수자(0 미기재·1 법인·2 그 밖), 거래유형 기재(1 기재·0 미기재), 등기일 기재(1/0)]
    sv = lambda v: v if isinstance(v, str) else ''
    TR = {k: [[int(str(d).replace('-', '')), int(p), fl(f), 1 if z == '직거래' else 0, round(float(a), 2), 0 if not sv(by) else 1 if by == '법인' else 2, 1 if sv(z) else 0, 1 if sv(rg).strip() else 0] for d, p, f, z, a, by, rg in zip(g['계약일자'], g['가격'], g['층'], g['거래유형'], g['전용면적'], g['매수자구분'], g['rgst'])]
          for k, g in S2.groupby(['lot', '평형'])}
    sale = [[lot, name[lot], built[lot], int(py), round(float(area.loc[(lot, py), 'min']), 2), round(float(area.loc[(lot, py), 'max']), 2), TR[(lot, py)]] for lot, py in types]
    lm = dict(meta, lux={'min': LUX_MIN // 10000, 'lots': len(LOTS), 'types': len(types), 'trades': int(sum(len(x[6]) for x in sale))})
    dump({'meta': lm, 'macro': load_macro(), 'types': sale}, os.path.join(OUT_LUX, 'lux_sale.json'))
    rent = {}
    for (lot, py), g in R2.groupby(['lot', '평형']):
        if (lot, py) not in TR:
            continue
        jj = g[g['유형'] == '전세']; ww = g[g['유형'] == '월세']
        gi = GU.index(lot.split('|')[0])
        # 전세 [계약일, 보증금, 층, 신고 전용면적, 계약구분, 종전 보증금, 종전 월세], 월세 [계약일, 월세, 보증금, 층, 신고 전용면적, 계약구분, 종전 보증금, 종전 월세]
        # 신고 전용면적(소수 2자리)은 대장 세부 면적(펜트하우스 등)별로 나눌 때 씀. 계약구분: 0 미기재, 1 신규, 2 갱신, 3 갱신(갱신요구권 사용). 종전 값은 없으면 0
        ck = lambda c, q: 1 if c == '신규' else (3 if q == '사용' else 2) if c == '갱신' else 0
        pv = lambda v: 0 if v != v else int(round(v))
        rent.setdefault(gi, {})[f'{lot}#{py}'] = [sorted([[int(d), int(round(v)), fl(f), round(float(e), 2), ck(c, q), pv(pd_), pv(pm)] for d, v, f, e, c, q, pd_, pm in zip(jj['d'], jj['보증금'], jj['층'], jj['전용면적'], jj['계약구분'], jj['갱신요구권사용'], jj['종전계약보증금'], jj['종전계약월세'])]),
                                                    sorted([[int(d), num(a), int(round(b)), fl(f), round(float(e), 2), ck(c, q), pv(pd_), pv(pm)] for d, a, b, f, e, c, q, pd_, pm in zip(ww['d'], ww['월세'], ww['보증금'], ww['층'], ww['전용면적'], ww['계약구분'], ww['갱신요구권사용'], ww['종전계약보증금'], ww['종전계약월세'])])]
    for gi in range(len(GU)):
        dump(rent.get(gi, {}), os.path.join(OUT_LUX, f'lux_rent_g{gi:02d}.json'))
    print(f'고가 아파트 집계 완료: 단지 {len(LOTS):,}, 타입 {len(types):,}')


def build_geo():
    """단지 좌표(data/geo.json, vworld_geo.py — 카카오 로컬 API) → 화면용 {lot: [경도, 위도]}"""
    src = os.path.join(ROOT, 'data', 'geo.json')
    if not os.path.exists(src):
        return
    G = json.load(open(src, encoding='utf-8')).get('g', {})
    dump({k: v[:2] for k, v in G.items()}, os.path.join(OUT_APT, 'geo.json'))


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


SPLITINFO = {}


def main():
    s, S, r = load()
    OLD, AMB = split_old(s, r)
    for df in (s, S, r):
        df['old'] = mark_old(df, OLD)
    SPLITINFO.update({'lots': len({l for l, _ in OLD}), 'sale': int(S['old'].sum()), 'rent': int(r['old'].sum()), 'amb': len(AMB)})
    print(f"옛 단지 구분: 지번 {SPLITINFO['lots']}곳 · 매매 {SPLITINFO['sale']:,}건 · 전월세 {SPLITINFO['rent']:,}건 (합계 화면에만 포함), 애매 {len(AMB)}건(한 단지로 둠)")
    for a in AMB:
        print('  애매:', ' | '.join(a))
    dump({'old': sorted([l, b] for l, b in OLD), 'amb': AMB}, os.path.join(OUT_APT, 'lot_split.json'))
    P, cm, last_ym, years = periods(S, r)
    meta = build_apt(s, S, r, P, cm, last_ym, years)
    build_agg(s, r)
    X = S[S['old']]   # 옛 단지 매매(합계 화면의 금액 범위 집계용): [구 번호, 계약년월, 거래금액(만원), 전용면적×100]
    GI = {g: i for i, g in enumerate(GU)}
    dump({'rows': [[GI[g], int(m), int(p), int(round(a * 100))] for g, m, p, a in zip(X['구'], X['ym'], X['가격'], X['전용면적']) if g in GI]},
         os.path.join(OUT_APT, 'site_xold.json'))
    Sc, rc = S[~S['old']].copy(), r[~r['old']].copy()   # 단지별 화면 = 지금 단지만
    build_trades(Sc, rc)
    build_lux(Sc, rc, meta)
    build_bldg()
    build_geo()


if __name__ == '__main__':
    main()
