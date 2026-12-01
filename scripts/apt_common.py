"""아파트 실거래 공통: 원자료 형식, 보관함(Release) 입출력, 기간 계산"""
import os, glob, json, subprocess, datetime
import pandas as pd

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), '..'))
RAW = os.path.join(ROOT, 'raw_apt')            # 작업용 원자료 폴더 (저장소에 올리지 않음)
MACRO = os.path.join(ROOT, 'data', 'macro.json')  # 금리·한국부동산원 지수 (저장소에 보관)
RELEASE = 'apt-data'                           # 원자료 보관함 이름
SEED_BRANCH = 'apt-seed'                       # 최초 1회 원자료 전달용 브랜치
KST = datetime.timezone(datetime.timedelta(hours=9))

SEOUL = {'종로구': '11110', '중구': '11140', '용산구': '11170', '성동구': '11200', '광진구': '11215', '동대문구': '11230',
         '중랑구': '11260', '성북구': '11290', '강북구': '11305', '도봉구': '11320', '노원구': '11350', '은평구': '11380',
         '서대문구': '11410', '마포구': '11440', '양천구': '11470', '강서구': '11500', '구로구': '11530', '금천구': '11545',
         '영등포구': '11560', '동작구': '11590', '관악구': '11620', '서초구': '11650', '강남구': '11680', '송파구': '11710', '강동구': '11740'}

# 원자료 열 (금액은 만원)
TRADE_COLS = ['d', 'gu', 'dong', 'jibun', 'name', 'area', 'floor', 'built', 'price', 'deal', 'buyer', 'seller', 'cancel', 'cday', 'rgst']
RENT_COLS = ['d', 'gu', 'dong', 'jibun', 'name', 'area', 'floor', 'built', 'dep', 'rent', 'ctype', 'rr', 'pdep', 'prent', 'term']
STR_COLS = {'gu', 'dong', 'jibun', 'name', 'floor', 'built', 'deal', 'buyer', 'seller', 'cancel', 'cday', 'rgst', 'ctype', 'rr', 'term'}


def now_kst():
    t = os.environ.get('RT_TODAY')  # 시험용: 'YYYY-MM-DD'
    if t:
        return datetime.datetime.strptime(t, '%Y-%m-%d').replace(tzinfo=KST)
    return datetime.datetime.now(KST)


def add_month(ym, k):
    y, m = divmod(ym, 100)
    m += k
    while m < 1:
        m += 12; y -= 1
    while m > 12:
        m -= 12; y += 1
    return y * 100 + m


def complete_month(today=None):
    """신고기한(계약 후 30일)이 지난 마지막 달: (오늘-30일)이 속한 달의 전달"""
    t = (today or now_kst()) - datetime.timedelta(days=30)
    return add_month(t.year * 100 + t.month, -1)


def read_raw(kind):
    cols = TRADE_COLS if kind == 'trade' else RENT_COLS
    files = sorted(glob.glob(os.path.join(RAW, f'apt_{kind}_*.csv.gz')))
    if not files:
        raise SystemExit(f'원자료가 없습니다: {RAW}/apt_{kind}_*.csv.gz')
    dt = {c: 'string' for c in cols if c in STR_COLS}
    df = pd.concat([pd.read_csv(f, dtype=dt, keep_default_na=False, na_values={c: [''] for c in cols if c not in STR_COLS}) for f in files], ignore_index=True)
    for c in cols:
        if c in STR_COLS:
            df[c] = df[c].fillna('').astype(str)
    return df[cols]


def write_year(kind, year, df):
    f = os.path.join(RAW, f'apt_{kind}_{year}.csv.gz')
    df.sort_values('d').to_csv(f, index=False, compression={'method': 'gzip', 'compresslevel': 9, 'mtime': 0})
    return f


def gh(*args, check=True, capture=False):
    r = subprocess.run(['gh', *args], cwd=ROOT, text=True, capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError(f'gh {" ".join(args)} 실패: {r.stderr.strip()}')
    return r


def load_macro():
    with open(MACRO, encoding='utf-8') as f:
        return json.load(f)


def save_macro(m):
    with open(MACRO, 'w', encoding='utf-8') as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
