# 홍프로듀싱 스케줄·할일 — 실연동 웹 앱 (Vercel + Notion REST API)

홍프로듀싱의 **PC·모바일 브라우저용 실제 제품**입니다. Vercel 무료 배포(정적 프론트 + Node.js Serverless Functions)와 실제 노션 REST API(`2022-06-28`)로 연결되며, 외부 npm 의존성은 0개입니다.

- 프론트: `public/index.html` (Pretendard, 밝은 라이트 UI, PC·모바일 반응형, 2탭 `할 일` · `대표님`)
- 백엔드: `api/state.js` · `api/clients.js` · `api/tasks.js` · `api/drive.js`(읽기 전용) + 공용 헬퍼 `api/_notion.js` · `api/_drive.js`
- 데이터: 실제 노션 `클라이언트 DB` · `업무DB` (확정된 DB ID·속성명을 코드에 고정)

---

## 1. 핵심 원칙 — 빈 DB 시작 · 기존 노션 행 보호

| 규칙 | 구현 |
| --- | --- |
| 기존 노션 행은 **조회도 수정도 하지 않는다** | 이 웹 앱이 만든 행에만 마커 `[웹앱등록]`을 남기고, `GET /api/state`는 마커 행만 조회 |
| 클라이언트 등록 마커 | 클라이언트 DB `진행 요약` rich_text 맨 앞에 `[웹앱등록]` |
| 할 일 생성 마커 | 업무DB `일정 규칙` rich_text 맨 앞에 `[웹앱등록]` |
| 상태 변경 보호 | `PATCH /api/tasks`는 `일정 규칙`에 `[웹앱등록]`이 있는 행만 변경 (없으면 403) |
| 아카이브 보호 | `DELETE /api/clients`는 `진행 요약`에 `[웹앱등록]`이 있는 클라이언트와 그에 연결된 `[웹앱등록]` 업무 행만 `archived: true` |
| 초기 화면 | 아무것도 없는 **0곳 · 0건 빈 화면**으로 시작 (`"등록된 클라이언트가 아직 없어요"`) |
| 중복 방지 | `일정 생성 키`에 결정적 키를 저장, 서버가 같은 키를 이미 알고 있으면 건너뜀 → 재시도해도 **중복 0건** |

---

## 2. 확정된 노션 DB ID · 속성명 (그대로 사용)

| 대상 | 값 |
| --- | --- |
| `NOTION_CLIENT_DB_ID` | `82f20f4a-1e7b-4e1f-aaaa-10ff4999daf5` |
| (data source) | `b22637f2-3b81-4d27-b870-c09e1c6caf6c` |
| `NOTION_TASK_DB_ID` | `8d7c8437-4a4c-46eb-9c50-226332a1909f` |
| (data source) | `4df6c23c-12cb-4894-80c3-72fc4b448a95` |

### 클라이언트 DB에 쓰는 속성

| 속성 | 타입 | 웹 앱이 쓰는 값 |
| --- | --- | --- |
| `클라이언트명` | title | 모달의 대표님명 |
| `월 진행 수량` | number | 2~6 (기본 4) |
| `첫 업로드 가능일` | date | 첫 업로드일 (기본 2027-01-19, 주말이면 다음 월요일로 보정) |
| `원고작성일` | date | 촬영일 −4영업일 |
| `촬영일` | date | 입력값, 비우면 첫 업로드일 −5영업일 |
| `계약 시작일` | date | 원고작성일(제작 사이클 시작) |
| `확인 상태` | select | `진행 중` |
| `이번 제작기간` | rich_text | `원고작성일 ~ 마지막 업로드일` |
| `진행 요약` | rich_text | `[웹앱등록] 월 4편 · 주 1회 · 첫 업로드 … · 촬영 … · 기간 …` ← **마커** |
| `업무 연결` | relation | 이 클라이언트로 만든 업무DB 행들 |

### 업무DB에 쓰는 속성

| 속성 | 타입 | 웹 앱이 쓰는 값 |
| --- | --- | --- |
| `작업명` | title | `릴스01 · 원고작성` (단건: 입력한 제목) |
| `클라이언트 연결` | relation | 클라이언트 DB 행 |
| `작업 상태` | select | 생성 시 `대기` → `진행 중` → `완료` (상태 버튼 클릭 시 PATCH) |
| `마감일` | date | 영업일 역산 마감일 |
| `일정 생성 키` | rich_text | `cycle:{name}:{YYYY-MM}:{NN}:{step}` / 단건 `manual:{name}:{stamp}:{rand}` |
| `일정 규칙` | rich_text | `[웹앱등록] 단계=원고작성 · 담당자=한별작가 · 규칙=…` ← **마커** |
| `기간 목표 수량` | number | 월 진행 편수 |

> 노션의 `진행 단계`·`작업 단계`는 formula 속성이라 쓰지 않습니다. `클라이언트`(select) 등 위 표에 없는 속성도 건드리지 않습니다.

---

## 3. 일정 생성 규칙

- `원고 = 촬영 −4영업일`
- `촬영 = 첫 업로드 −5영업일` (모달에서 촬영일을 넣으면 그 날짜. 한 사이클의 모든 릴스가 이 촬영일을 공유)
- `편집 = 업로드 −2영업일` (단, 촬영보다 앞서면 `촬영 +2영업일`)
- `업로드 = 주기별` — `주 1회` +7일 / `주 2회` 월~수는 +3일, 목~금은 +4일 / `격주` +14일. 주말이면 다음 월요일로 이동
- 영업일 = 월~금 (주말만 제외, 공휴일 표는 두지 않음)
- 한 달 편수 N편 → 릴스 `01..N` × 4단계(`script`·`shoot`·`edit`·`upload`) = `4N`개 업무 행
- 단계별 기본 담당자 표기: 원고작성 `한별작가`, 촬영·편집디렉팅 `경은PD`, 업로드 `sonsuu`
- 단건 할 일은 제목 키워드로 단계를 추정합니다(업로드/게시 → 업로드, 촬영 → 촬영, 원고/대본/작성 → 원고, 편집/자막/썸네일/컷/영상 → 편집, 그 외 → 기타). 클라이언트 진행표의 `완료/총편수`는 사이클(`cycle:`) 행만 셉니다.

### 예시 — 최태영 · 4편 · 주 1회 · 첫 업로드 2027-01-19

| 단계 | 마감일 | 생성 키 |
| --- | --- | --- |
| 원고작성 | 2027-01-06 (수) | `cycle:최태영:2027-01:01:script` |
| 촬영 | 2027-01-12 (화) | `cycle:최태영:2027-01:01:shoot` |
| 편집디렉팅 | 2027-01-15 (금) | `cycle:최태영:2027-01:01:edit` |
| 업로드 | 2027-01-19 (화) | `cycle:최태영:2027-01:01:upload` |

(릴스 02~04는 업로드 1/26 · 2/2 · 2/9, 원고는 모두 1/6, 촬영은 모두 1/12)

---

## 4. API

모든 응답은 JSON이며 `Cache-Control: no-store`입니다. 노션 오류·토큰 미설정은 **한국어 `error` 메시지**로 돌려줍니다.

### `GET /api/drive`

- `GOOGLE_SERVICE_ACCOUNT_JSON` 미설정 → `200 { ok:true, configured:false, reels:[] }`
- 설정됨 → 화면에 보이는(`[웹앱등록]`) 대표님의 끝나지 않은 릴스마다 찾은 파일 이름·올라온 날·링크. 읽기만 하고 노션·드라이브를 바꾸지 않는다

### `GET /api/state`

- `NOTION_TOKEN` 미설정 → `200 { ok:true, configured:false, clients:[], tasks:[] }`
- 설정됨 → `[웹앱등록]` 마커가 있는 행만:

```json
{
  "ok": true,
  "configured": true,
  "fetched_at": "2026-12-22T06:30:00.000Z",
  "clients": [
    { "id": "…", "name": "최태영", "monthly_count": 4, "first_upload": "2027-01-19",
      "script_date": "2027-01-06", "shoot_date": "2027-01-12", "contract_start": "2027-01-06",
      "period": "2027-01-06 ~ 2027-02-09", "check_status": "진행 중", "cadence_label": "주 1회",
      "summary": "[웹앱등록] …", "notion_url": "https://www.notion.so/…" }
  ],
  "tasks": [
    { "id": "…", "title": "릴스01 · 원고작성", "client_id": "…", "client_name": "최태영",
      "status": "대기", "due": "2027-01-06", "gen_key": "cycle:최태영:2027-01:01:script",
      "step": "script", "stage": "원고", "stage_label": "원고작성", "assignee": "한별작가",
      "is_cycle": true, "notion_url": "https://www.notion.so/…" }
  ]
}
```

- `tasks[]`에는 회차 묶음용 읽기 전용 값도 들어갑니다: `parent_id`(상위 항목) · `round`(계약 회차) · `round_order`(계약 순번) · `round_start`/`round_end`(계약 시작일/마감일) · `topic`(콘텐츠) · `editor`(편집자). 값이 없으면 빈 값입니다.

### `POST /api/clients`

요청: `{ "name": "최태영", "monthly_count": 4, "first_upload": "2027-01-19", "cadence": "weekly", "shoot_date": "" }`

- `cadence`: `weekly`(주 1회) | `twice_weekly`(주 2회) | `biweekly`(격주)
- 동작: 클라이언트 DB 행 1건 → 업무DB `4 × 편수`건 생성(동시성 3) → 클라이언트 `업무 연결` relation PATCH
- 응답: `{ ok:true, client_page_id, created_client, created_tasks, skipped_tasks, summary }`
- 같은 이름·같은 첫 업로드일로 다시 호출하면 기존 클라이언트 행을 재사용하고 이미 있는 키는 건너뜁니다(재시도 멱등).
- `monthly_count`는 2~6으로 클램프, 잘못된 날짜·빈 이름은 400.

### `DELETE /api/clients?id={client_page_id}`

- 마커 확인 후 연결된 `[웹앱등록]` 업무 행 → 클라이언트 행 순서로 `archived: true`.
- 기존 노션 행이면 403. 응답: `{ ok:true, archived_client, archived_tasks }`.

### `POST /api/tasks`

요청: `{ "title": "최태영 썸네일 수정", "due": "2026-12-24", "assignee": "한별작가", "client_id": "…", "client_name": "최태영" }`

- `일정 규칙` 앞에 `[웹앱등록]`, `일정 생성 키`에 `manual:…` 기록. 클라이언트의 `업무 연결`에도 추가.

### `PATCH /api/tasks`

요청: `{ "id": "업무 페이지 ID", "status": "진행 중" }`

- 허용 상태: `대기` · `진행 중` · `검토 요청` · `수정 중` · `완료`
- `[웹앱등록]` 마커가 없는 행은 403.

날짜 저장 요청: `{ "id": "업무 페이지 ID", "due": "2026-12-30", "time": "14:00", "expected": "" }`

- `마감일`만 바꿉니다. `time`은 선택(한국 시간), `expected`는 화면이 알고 있던 현재 값입니다.
- 마커가 없는 행은 403, 이미 `완료`인 단계와 그 사이 노션에서 날짜가 바뀐 행은 409로 거부합니다.
- 업로드일은 상위 릴스 행의 `마감일`에도 같은 날짜를 넣습니다. 다른 단계의 날짜는 다시 계산하지 않습니다. 구글 캘린더에는 쓰지 않습니다.

---

## 5. 배포 준비 — 노션 토큰 · Vercel

### 5-1. 노션 내부 통합(Internal Integration) 만들기

1. 노션 → 설정 → 연결(Connections) → 개발자 → **내 통합** → 새 통합 만들기
2. 권한(기능): **콘텐츠 읽기 / 삽입 / 업데이트** 허용 → 저장
3. 시크릿(`ntn_…`) 복사 → 이 값이 `NOTION_TOKEN`
4. 통합에 DB 접근 권한 주기: 노션에서 `클라이언트 DB` 페이지와 `업무DB` 페이지를 열어 우측 상단 `…` → **연결(Connections)** → 방금 만든 통합 추가. (두 데이터베이스 페이지 모두 필요)

### 5-2. Vercel 무료 배포

```bash
cd work/schedule-web-app
vercel            # 미리보기 배포 (처음이면 로그인·프로젝트 이름 확인)
vercel env add NOTION_TOKEN production    # 시크릿 ntn_... 입력 (Preview·Development도 필요하면 반복)
vercel --prod     # 프로덕션 배포
```

또는 Vercel 대시보드 → **Add New → Project** → 이 폴더를 Git 저장소로 올려 Import →
**Environment Variables**에 `NOTION_TOKEN` 추가 → Deploy.
Root Directory는 이 폴더(`work/schedule-web-app`)입니다. Build Command·Install Command는 비워 두어도 됩니다(의존성 0개, 정적 `public/` + `api/` 자동 인식).

`.env.example` 참고:

| 변수 | 필수 | 설명 |
| --- | --- | --- |
| `NOTION_TOKEN` | 필수 | 노션 내부 통합 시크릿 (`ntn_…`) |
| `NOTION_CLIENT_DB_ID` / `NOTION_TASK_DB_ID` | 선택 | 기본값 = 확정된 실제 DB ID |
| `NOTION_CLIENT_DATA_SOURCE_ID` / `NOTION_TASK_DATA_SOURCE_ID` | 선택 | 기본값 = 확정된 데이터 소스 ID |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | 선택 | 구글 서비스 계정 키 JSON 전체. 넣으면 드라이브 완료 제안이 켜진다 |
| `DRIVE_CLIENTS_FOLDER_ID` | 선택 | 기본은 이름이 `01클라이언트`인 폴더를 찾는다. 못 찾을 때만 폴더 ID를 넣는다 |
| `NOTION_API_VERSION` | 선택 | 기본 `2022-06-28`. 데이터 소스 API로 운영하려면 `2025-09-03` |

> 토큰만 넣으면 바로 실제 노션 쓰기가 됩니다. 토큰을 아직 넣지 않아도 앱은 `configured:false`로 안전하게 뜨고, 상단에 `NOTION_TOKEN` 안내 배너를 보여 줍니다.

### 드라이브 연결 (선택)

1. 구글 클라우드에서 서비스 계정을 만들고 Google Drive API를 켠다.
2. 드라이브의 `01클라이언트` 폴더를 서비스 계정 이메일에 **뷰어**로 공유한다.
3. 서비스 계정 키 JSON을 Vercel 환경변수 `GOOGLE_SERVICE_ACCOUNT_JSON`에 넣고 다시 배포한다. 코드·문서·커밋·대화에는 넣지 않는다.

요청 권한은 `drive.metadata.readonly`라 파일 이름·만든 날·링크만 읽을 수 있고 본문은 읽지 못한다.

> 아직 실제 드라이브로 연결해 보지 않았다. 연결하면 앱 주소를 아는 사람에게 파일 이름과 링크도 보이므로, 앱의 접근 보호(`schedule-system/README.md`의 D-12)를 먼저 확인한다.

### 5-3. 노션 API 버전 메모

- 기본(`2022-06-28`): `POST /v1/databases/{database_id}/query`, 페이지 생성 `parent: { database_id }`, 아카이브 `{ archived: true }`
- 선택(`2025-09-03`): `POST /v1/data_sources/{data_source_id}/query`, 페이지 생성 `parent: { type:'data_source_id', data_source_id }`, 아카이브 `{ in_trash: true }`
- `queryMarkedPages`는 필터(`rich_text.contains '[웹앱등록]'`) 결과를 JS에서 한 번 더 확인해 마커 없는 행·휴지통 행을 제외합니다.
- 429·502·503·504는 `Retry-After` 기준으로 최대 2회 재시도합니다. 업무 행 생성은 동시성 3으로 제한해 레이트 리밋을 피합니다.

---

## 6. 파일 구조

```
work/schedule-web-app/
├── api/
│   ├── _notion.js      노션 REST 헬퍼(2022-06-28) · 영업일 계산 · 사이클/키 생성 · 상태 변환 · 응답 유틸
│   ├── state.js        GET   /api/state    — 마커 행만 조회 (configured:false 처리 포함)
│   ├── clients.js      POST  /api/clients  — 클라이언트 1행 + 업무 4N행 생성(중복 키 건너뜀)
│   │                   DELETE /api/clients?id= — 마커 행만 archived:true
│   └── tasks.js        POST  /api/tasks    — 단건 할 일 생성
│                       PATCH /api/tasks    — 작업 상태 즉시 업데이트(마커 행만)
├── public/
│   └── index.html      PC·모바일 반응형 SPA (Pretendard, 라이트 UI, 2탭: 할 일 · 대표님)
├── vercel.json         정적 출력(public) · 함수 maxDuration · /api no-store 헤더
├── package.json        의존성 0 · Node ≥18
├── .env.example        환경변수 예시
└── README.md
```

검증 스크립트: `work/schedule-web-app-verify/verify.py` (Node 미설치 환경이라 Python `quickjs`로 JS 구문·런타임을 검증)

---

## 7. 화면 구성

- **헤더**: 앱명 `홍프로듀싱 스케줄·할일` · 노션 상태 배지(`노션 연결됨` / `노션 미연결` / `노션 오류`) · `새로고침` · `+ 클라이언트`
- **TAB 1 `할 일`**
  - 빈 상태: `등록된 클라이언트가 아직 없어요` + `+ 첫 클라이언트 등록`
  - 단건 할 일 빠른 추가(제목 / 대표님 / 마감일 / 담당자 표기)
  - 필터: `전체 · 원고 · 촬영 · 편집 · 업로드` 칩, `완료 숨기기` 토글, 선택한 대표님 해제 칩
  - `긴급태스크`(맨 위): 릴스마다 지금 할 일 1개를 정해 문장과 버튼 1개로 제안. 예: `원고를 작성해 주세요` + `원고 작성하기`. 원고 1일 전·촬영 3일 전·업로드 4일 전부터 뜨고, 촬영일은 회차 9일차까지 정하게 한다. 빨강(지남) → 초록(드라이브 감지) → 주황(기준일 안·기다리는 일) → 파랑(여유 있는 날짜 미정) 순. 판정표는 `schedule-system/docs/02-page-todo-urgent.md` 2-6절
  - 드라이브 완료 제안(연결했을 때만): 촬영본·편집본·최종 영상이 있으면 날짜 재촉 대신 `촬영 완료 처리하기` 등을 제안한다. 긴급태스크와 릴스 행에서 같은 창을 열고, 사람이 눌러야만 완료된다. 규칙은 같은 문서 2-7절
  - `촬영/편집/업로드 확인하기` 창: 했으면 그 단계를 `완료`로, 아직이면 새 날짜로 저장. 릴스마다 다르게 고를 수 있다
  - `원고 작성하기`·`검수하기`·`편집 넘기기`는 노션 행을 연다(여러 편이면 급한 순으로 고르기). 돌아오면 상태를 다시 읽는다
  - `진행 중 회차`: 대표님 × 회차마다 카드 1장(기간 · 편수 · 상태 · 원고/촬영/업로드 요약), 시급 순. 펼치면 진행 막대와 릴스별 단계 상태 버튼(`대기 → 진행 중 → 완료 → 대기`, 클릭 시 `PATCH /api/tasks`)
  - `그 밖의 할 일`: 회차에 묶이지 않은 단건 할 일(마감일 순)
  - `나중에 처리할 예정 · 완료된 회차`: 접힌 상태가 기본. 확인 상태가 `계약만료`인 대표님의 릴스는 숨김
  - `일정 정하기` 창: 날짜 없는 원고·촬영·업로드를 회차별로 모아 정한다. 원고·촬영은 `같은 날`(기본)·`편마다 다르게`, 업로드는 첫 날짜 + 간격으로 채운 뒤 편별 수정. 순서가 어긋나거나 주말·기간 밖이면 안내만 하고 막지 않는다. 저장 뒤 노션을 다시 읽어 확인된 것만 성공으로 알린다
  - 릴스의 날짜를 누르면 그 릴스의 날짜를 바꾸고, 같은 회차에서 같은 날로 잡힌 릴스도 골라 함께 바꿀 수 있다(업로드는 1편씩)
- **TAB 2 `대표님`**
  - 대표님 카드: 4칸 진행표(`원고 | 촬영 | 편집 | 업로드`, `완료/총편수` + 다음 마감일) · `노션에서 열기 ↗` · `아카이브(삭제)`
  - 카드 클릭 → 해당 대표님으로 필터된 `할 일` 탭 이동
  - 아카이브는 확인 모달을 거쳐 `DELETE /api/clients`
- **`+ 클라이언트` 모달**: 대표님명* · 월 진행 편수*(2~6, 기본 4) · 첫 업로드일*(기본 2027-01-19) · 업로드 주기 · 촬영일(선택, 비우면 자동) + 영업일 역산 미리보기
- **오류 표시**: 상단 배너(노션 오류·토큰 미설정 안내), 모달 내 오류, 토스트(성공/실패)

---

## 8. 배포 전 체크리스트

- [ ] 먼저 `NOTION_TOKEN`을 **비운 채** 배포하면 `configured:false`(빈 화면 + 안내 배너) 확인 가능
- [ ] `NOTION_TOKEN` 설정 후 → 초기 화면이 **0곳 · 0건**인지 확인 (기존 노션 행이 보이면 안 됨)
- [ ] `+ 클라이언트` 등록 → 노션 `클라이언트 DB`에 1행, `업무DB`에 `4 × 편수`행 생성 확인. 두 행 모두 `진행 요약`·`일정 규칙`에 `[웹앱등록]`이 맨 앞에 있는지
- [ ] 상태 버튼 클릭 → 노션 `작업 상태`가 실제로 바뀌는지
- [ ] 아카이브 → 클라이언트 + 생성 업무 행이 노션 휴지통으로 가고, 기존 노션 행은 그대로인지
- [ ] 아직 이 저장소에서는 **배포·실제 노션 API 호출을 하지 않았습니다.** 위 체크는 첫 배포 후에 수행하세요.

---

## 9. 로컬 검증 (이미 수행됨)

```
$ python3 work/schedule-web-app-verify/verify.py
총 134개 검사 · 실패 0개
ALL PASS
```

- `api/*.js` 4개 + `public/index.html` 인라인 스크립트 구문 검증
- 영업일 역산(원고·촬영·편집·업로드, 주말 보정, 주 1회/주 2회/격주) 단위 테스트
- 모의 노션 REST 서버로 `state`/`clients`/`tasks` 핸들러 엔드투엔드(등록·중복 0건·상태 변경·아카이브·마커 없는 행 보호·오류 매핑)
- DOM 스텁으로 프론트엔드 렌더·필터·상태 순환·모달 미리보기·폼 제출 스모크 테스트
- `work/schedule-web-app-verify/screenshot.py`: 인프로세스 모의 HTTP 서버 + Playwright Chromium으로 실제 렌더 확인 (`screens/*.png` — 데스크톱/모바일 할 일·대표님·모달·빈 상태, 콘솔 오류 0건)
