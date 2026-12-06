# realtyboard 작업 규칙

서울 부동산 실거래 대시보드. 사용자는 부동산 실무자(개발자 아님) — 한국어로, 짧고 사실 위주로 보고한다.

## 원칙(반드시 지킴)
- 사실만 보여준다. 개인 의도·보정 금지: 자체 가격지수, 직거래 제외 보정, 구성고정 보정, 임의 임계값을 만들지 않는다.
- 표본이 적으면 걸러내지 말고 ※ 표시만 한다.
- 추천·목록은 객관 정렬만 하고 "선정 판단 없음"을 밝힌다.
- 단지·타입 단위는 증감률 대신 건수·중위가·가격 범위로 보여준다.
- 보고 문구는 팩트 기반, 평가성 표현 금지.
- 지수는 한국부동산원 지수로 일원화(KB 지수 쓰지 않음).

## 보안·저장소
- API 키는 GitHub Secrets에만 둔다(DATA_GO_KR_KEY, REB_KEY, ECOS_KEY, SEOUL_KEY). 코드·문서·로그에 값을 남기지 않는다.
- main에 직접 push해도 된다(사용자 허락). push 전에 항상 `git pull --rebase origin main` — 다른 세션과 Actions 실행도 같은 저장소에 커밋한다.

## 구조
- GitHub Pages(Actions 배포): `/`(상업용, 다른 세션 담당), `/apt/`(아파트), `/lux/`(고가 아파트). 소스는 `site/`.
- `site/apt/data`, `site/lux/data`는 git에 없음 — 배포 때 만들어진다. 화면 확인은 배포된 사이트나 실데이터를 받아서 한다.
- 워크플로
  - `update.yml`: 매일 06:07 KST 실거래 갱신+배포. `site/`·`scripts/`·워크플로 push 때는 데이터를 새로 받지 않고 다시 빌드·배포만. update→deploy 두 job.
  - `bldg.yml`: 03:37 KST 서울시 건축물대장 기본정보(`scripts/seoul_bldg.py`).
  - `seoul_expos.yml`: 타입별 세대수(`scripts/seoul_expos.py`, 전유공유면적표 약 2천만 줄). XML로 받음(JSON은 22자리 일련번호가 뭉개져 호가 합쳐짐). 전체 집계 때 호 단위 기준본 base.csv.gz를 Release에 남기고, 이후 전체는 다시 받지 않음. 매일 04:23 KST에 WORK_DTTM(작업일시) 조건으로 그날 바뀐 줄만 받음(1분 안팎). 변경분은 Release `bldg-expos`의 delta.csv.gz에 쌓고, 변경분이 닿은 단지만 기준본+변경분으로 다시 세어 `data/bldg_types.json` 갱신. 진행 상태 `data/bldg_types_inc.json`. 전체 다시 받기는 수동 실행 때 full 체크(수십 시간, 블록 이어받기·자동 재실행).
  - `update.yml`·`bldg.yml`은 concurrency `rt-update` 공유(대기 실행은 1개만 남음).
- 고가 아파트 탭 비교 기간 기능은 꺼 둠(2026-12-05 사용자 요청). `site/lux/index.html`의 `const CMP=false`를 true로 바꾸면 비교 기간 입력·증감·비교 열·프리셋 'vs' 문구가 모두 돌아옴.
- 아파트 탭 기간 비교(전년 동기 등 증감)도 꺼 둠(2026-12-05). `site/apt/index.html`의 `const CMPON=false`를 true로 바꾸면 돌아옴.
- 아파트 탭 최근 매매 거래 목록도 꺼 둠(2026-12-06). `site/apt/index.html`의 `const RECON=false`를 true로 바꾸면 돌아옴.
- 고가 아파트 탭 타입은 건축물대장에서 한 평형 안 소수점 전용면적이 2가지 이상이면 면적별 별도 타입(2026-12-06, 나인원한남 펜트 구분 요청). 거래는 신고 면적이 대장 면적과 소수 둘째 자리까지 같을 때만 붙임(일치율 99.8%), 거래 없는 타입도 표시. 아파트 탭은 정수 평형 유지 + 상세 창 '같은 평형 안 전용면적 구분' 표. 화면에서 세분: `site/lux/index.html`의 `splitTypes()`.
- GitHub 예약 실행(schedule)은 가끔 안 돈다 — 실행 기록을 확인하고 빠졌으면 수동 실행(workflow_dispatch).
