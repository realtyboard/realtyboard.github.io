# 서울 실거래 동향 대시보드

공공데이터포털 API로 서울 상업업무용 부동산 매매 실거래를 매일 자동으로 갱신해 보여주는 상담 근거 자료용 사이트입니다.

- 사이트 주소: https://coconutberry00700-lgtm.github.io/seoul-rt-dashboard/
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

## 관리

- 바로 갱신: 저장소 **Actions** 탭 → 왼쪽 "실거래 데이터 갱신 및 사이트 배포" → **Run workflow**
- 실행 결과: Actions 탭에서 각 실행을 누르면 갱신 건수 요약이 보입니다. 실패하면 GitHub이 가입 이메일로 알려줍니다.
- 인증키: Settings → Secrets and variables → Actions → `DATA_GO_KR_KEY` (사이트·코드에는 들어 있지 않음)
- 갱신 기간 바꾸기: `update.yml`의 `python scripts/update.py` 앞에 `RT_MONTHS: '6'` 같은 환경변수를 추가

## 유의사항

- 공개 자료 기반 참고용 집계로 공식 통계(신고일 기준)와 다를 수 있습니다.
- 최근 1~2개월은 신고기한(계약 후 30일) 내 미신고분이 있어 건수가 적게 잡힙니다.
- 매수·매도 주체(개인/법인)는 2024년 계약분부터 공개되어 있습니다.
