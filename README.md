# 서울 실거래 동향 대시보드

공공데이터포털 API로 서울 실거래를 매일 자동으로 갱신해 보여주는 상담 근거 자료용 사이트입니다.

| 페이지 | 주소 | 내용 |
|---|---|---|
| 상업업무용 | https://realtyboard.github.io/ | 상업업무용 부동산 매매 (2006년~) |
| 아파트 | https://realtyboard.github.io/apt/ | 서울 아파트 매매·전월세, 구·동·단지·평형, 금리·한국부동산원 구별 지수 (2019년~) |
| 고가 아파트 | https://realtyboard.github.io/lux/ | 50억 이상 거래 이력 단지·타입별 실거래, 직전 최고가 대비 |

- 사이트 주소: https://realtyboard.github.io/
- 데이터: 국토교통부 상업업무용 부동산 매매 실거래가 자료(공공데이터포털 API), 2006년 1월~
- 갱신: 매일 오전 6시경(한국시간) 서울 25개 구의 최근 3개월을 다시 받아 같은 기간을 교체 (늦게 들어온 신고·해제 반영)

## 구성

| 경로 | 내용 |
|---|---|
| `site/index.html` | 대시보드 화면 |
| `site/data/` | 연도별 실거래 데이터(`part_연도.json`)와 요약(`manifest.json`) |
| `scripts/update.py` | 최근 3개월 재수집·병합 프로그램 |
| `scripts/rtdata.py` | 데이터 파일 읽기/쓰기 |
| `.github/workflows/update.yml` | 매일 자동 실행 + 사이트 배포 설정 |
| `site/apt/`, `site/lux/` | 아파트·고가 아파트 화면 (화면용 집계 파일은 매 실행 때 새로 만들어 배포, 저장소에는 없음) |
| `scripts/apt_update.py` | 아파트 원자료 최근 3개월 교체 + 금리·한국부동산원 지수 갱신 |
| `scripts/apt_build.py` | 아파트 원자료 → 화면용 집계 (조회·비교 기간은 실행일 기준 자동 계산) |
| `data/macro.json` | 기준금리 결정 이력, 주담대 금리, 한국부동산원 아파트 매매·전세가격지수(서울·25개 구) |
| Releases → `apt-data` | 아파트 원자료 보관함(연도별 압축 CSV). 매일 최근 3개월 파일만 교체. 직접 수정하지 마세요 |

## 관리

- 바로 갱신: 저장소 **Actions** 탭 → 왼쪽 "실거래 데이터 갱신 및 사이트 배포" → **Run workflow**
- 실행 결과: Actions 탭에서 각 실행을 누르면 갱신 건수 요약이 보입니다. 실패하면 GitHub이 가입 이메일로 알려줍니다.
- 인증키: Settings → Secrets and variables → Actions → `DATA_GO_KR_KEY` (사이트·코드에는 들어 있지 않음)
- 아파트용 API: 같은 인증키로 공공데이터포털에서 「국토교통부_아파트 매매 실거래가 상세 자료」, 「국토교통부_아파트 전월세 실거래가 자료」 활용신청(자동승인)이 되어 있어야 합니다. 안 되어 있으면 아파트는 기존 자료로 화면만 다시 만들고 Actions 요약에 경고가 남습니다(상업용 갱신은 계속 진행).
- 한국은행 ECOS 인증키(선택): `ECOS_KEY` 비밀값을 등록하면 금리를 안정적으로 받습니다. 없으면 샘플키로 시도합니다.
- 갱신 기간 바꾸기: `update.yml`의 `python scripts/update.py` 앞에 `RT_MONTHS: '6'` 같은 환경변수를 추가

## 유의사항

- 공개 자료 기반 참고용 집계로 공식 통계(신고일 기준)와 다를 수 있습니다.
- 최근 1~2개월은 신고기한(계약 후 30일) 내 미신고분이 있어 건수가 적게 잡힙니다.
- 매수·매도 주체(개인/법인)는 2024년 계약분부터 공개되어 있습니다.
- 아파트 조회 기준월은 신고기한(30일)이 지난 마지막 달로 자동 계산되며, 그 이후 계약분은 잠정치입니다.


### 한국부동산원 구별 지수
- R-ONE Open API(전국주택가격동향조사 (월) 매매가격지수_아파트 A_2024_00045, (월) 전세가격지수_아파트 A_2024_00050), 서울·25개 구.
- Secrets에 `REB_KEY`(R-ONE 인증키)를 등록하면 매일 전체 기간을 다시 받아 `data/macro.json`의 `reb`에 저장합니다. 키가 없거나 실패하면 기존 값 유지.


### 단지 기본정보 (서울시 건축물대장)
- 원천: 서울 열린데이터광장 서울시 건축물대장(인증키 `SEOUL_KEY`).
- `scripts/seoul_bldg.py` + `bldg.yml`(매일 03:37 KST): 총괄표제부(aiVBigDjrRecapTitle)·표제부(vBigDjrTitle) 전체를 받아 단지(구|법정동|지번)별 사용승인일·세대수·동수·최고층·주차·용적률 → `data/bldg.json`. 몇 분 걸림.
- `scripts/seoul_expos.py` + `seoul_expos.yml`(매일 04:23 KST): 전유공유면적표(vBigDjrExposPubuseArea, 약 2천만 줄) 전체 집계본(호별 전유면적 합 → 단지·평형별 세대수 `data/bldg_types.json`)을 기준으로, XML로 받음(JSON은 22자리 일련번호가 뭉개짐). 전체 집계 때 호 단위 기준본(Release `bldg-expos`의 base.csv.gz)을 남기고, 이후 매일 WORK_DTTM 조건으로 그날 바뀐 줄만 받아 닿은 단지만 다시 셈(1분 안팎). 전체 다시 받기는 수동 실행 때 full 체크(수십 시간, 50쪽 블록을 Release `bldg-expos`에 이어받기).
- 화면용은 `apt_build.py`가 두 파일을 합쳐 `site/apt/data/bldg.json`으로 만듦.
