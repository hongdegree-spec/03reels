# 홍프로듀싱 스케줄·할일 — 실연동 웹 앱 (Vercel + Notion REST API)

> 서비스 전체 설계 최종본: [`../schedule-system/docs/00-service-blueprint.md`](../schedule-system/docs/00-service-blueprint.md)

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
| 기존 행 불러오기 (예외) | `+ 클라이언트 > 노션에서 선택 +`로 **사용자가 직접 고른** 클라이언트 DB 행 1개만 수정한다. 일정 칸(`월 진행 수량`·`첫 업로드 가능일`·`원고작성일`·`촬영일`·`계약 시작일`·`이번 제작기간`, 비었거나 `계약만료`인 `확인 상태`)과 `진행 요약`·`업무 연결`만 쓰고, 이름·드라이브 폴더·결제 칸은 건드리지 않는다. 바꾸기 전 값은 `진행 요약`의 `연동=기존행 · 이전=…`에 남긴다 |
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
| `일정 규칙` | rich_text | `[웹앱등록] 단계=원고작성 · 담당자=미배정 · 규칙=…` ← **마커**. 이름만 적은 담당자는 끝에 `\|w=이름` |
| `담당자` | people | 노션 사람(게스트 포함)을 고르면 그 사람. 이름만 적거나 미배정이면 비운다 |
| `편집자` | rich_text | 편집 단계에만. 실제로 편집하는 사람 |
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
- 담당자 기본값은 모든 단계 `미배정`. 특정인을 자동으로 넣지 않는다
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
- 설정됨 → 화면에 보이는(`[웹앱등록]`) 대표님의 릴스마다 찾은 폴더 링크와 파일 이름·올라온 날·링크. 읽기만 하고 노션·드라이브를 바꾸지 않는다

### `POST /api/extend`

연장한 다음 회차를 등록한다. `{ do, client_id, start, … }`에서 `do`가 할 일 1가지를 정하고, 모두 다시 불러도 두 번 만들지 않는다.

| `do` | 하는 일 |
| --- | --- |
| `reels` | 업무DB에 상위 릴스 N행과 단계별 하위 4행씩. 번호는 그 대표님의 가장 큰 릴스 번호 다음부터. 기간이 겹치는 회차가 있으면 만들지 않는다(409) |
| `folders` | 원고가 끝난 릴스만 대표님 개인 폴더 안에 `번호_주제` 폴더를 만들고(같은 번호 폴더가 있으면 그대로 사용. 평소에는 `PATCH /api/tasks`로 원고를 완료할 때 만든다) 상위 릴스 `결과 링크`에 주소 저장 |
| `calendar` | 그 회차의 원고·촬영·업로드 날짜에 구글 캘린더를 맞춘다. 앱이 넣은 일정만 옮기고, 지우지 않는다 |
| `skip` | 연장하지 않기로 한 기록을 남겨 알림을 끈다 |

일정 생성 키는 `round:{대표님 행 ID}:{시작일}:{순서}:{parent|단계}`이다.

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
      "step": "script", "stage": "원고", "stage_label": "원고작성", "assignee": "미배정", "assignee_ids": [],
      "is_cycle": true, "notion_url": "https://www.notion.so/…" }
  ]
}
```

- `tasks[]`에는 회차 묶음용 읽기 전용 값도 들어갑니다: `parent_id`(상위 항목) · `round`(계약 회차) · `round_order`(계약 순번) · `round_start`/`round_end`(계약 시작일/마감일) · `topic`(콘텐츠) · `editor`(편집자) · `folder_url`(`결과 링크`가 드라이브 폴더일 때만). `clients[]`의 `folder_url`은 `드라이브 폴더`입니다. 값이 없으면 빈 값입니다.

### `POST /api/clients`

> **2026-12-31 결정 (미리보기까지만, 실서버 반영 전):** 새 클라이언트 등록은 두 단계다. 화면은 이 요청으로 클라이언트 DB 1행만 쓰고(`client_only: true`), 릴스와 할 일은 이어서 여는 회차 창(정산 확인 → 날짜)이 `POST /api/extend`(`do=reels`)로 만든다. 화면은 `shoot_date`와 `field`를 더 보내지 않는다. 기준은 `schedule-system/docs/03-page-clients.md` 5절이다. 아래는 `client_only` 없이 부를 때의 동작이다.

요청: `{ "name": "최태영", "monthly_count": 4, "contract_start": "2027-01-05", "contract_end": "", "shoot_date": "" }`

- `contract_end`(선택): 계약 종료일. 비우면 시작일부터 한 달. 시작일보다 뒤, 62일까지이고 아니면 400.
- `contract_start`: 계약 시작일. 그날부터 `contract_end`까지가 회차 기간이고, 원고 +3일 · 촬영 +9일 마지노선 · 업로드는 촬영 +3영업일부터 기간 끝까지 고르게(`api/_notion.js planMonth`, 다음 회차 시작하기와 같은 규칙). `shoot_date`는 계약 기간 안이어야 합니다.
- 예전 방식: `contract_start` 없이 `first_upload`·`cadence`(`weekly`|`twice_weekly`|`biweekly`)를 보내면 첫 업로드일에서 거꾸로 계산합니다(화면은 더 쓰지 않음).
- 동작: 클라이언트 DB 행 1건 → 업무DB `4 × 편수`건 생성(동시성 3) → 클라이언트 `업무 연결` relation PATCH
- 응답: `{ ok:true, client_page_id, created_client, created_tasks, skipped_tasks, summary }`
- 같은 이름·같은 계약 시작일(예전 방식은 첫 업로드일)로 다시 호출하면 기존 클라이언트 행을 재사용하고 이미 있는 키는 건너뜁니다(재시도 멱등).
- `monthly_count`는 2~6으로 클램프, 잘못된 날짜·빈 이름은 400.
- `link_id`(클라이언트 DB 페이지 id)를 같이 보내면 새 클라이언트 행을 만들지 않고 그 기존 행에 일정을 채워 연결합니다. 이름은 노션 행 이름을 씁니다. 응답에 `linked_client:true`. 이미 앱에 보이는 행이면 409, 다른 DB의 페이지면 404.
- 같은 이름의 대표님이 노션에 이미 있으면 409 `{ exists:true, match:[{id,name}] }` — 화면이 그 행과 연결하는 버튼을 보여 줍니다.

### `GET /api/clients?candidates=1`

- 노션 클라이언트 DB에 있지만 이 앱에 안 보이는 대표님 목록(불러오기 후보). 읽기만 합니다.
- 응답: `{ ok:true, candidates:[{ id, name, check_status, test, monthly_count, first_upload, shoot_date, task_count, ended, notion_url }] }` — `계약만료`는 뒤로.

### `DELETE /api/clients?id={client_page_id}`

- 마커 확인 후 연결된 `[웹앱등록]` 업무 행 → 클라이언트 행 순서로 `archived: true`.
- 기존 노션 행이면 403. 응답: `{ ok:true, archived_client, archived_tasks }`.
- 불러와 연결한 행(`연동=기존행`)은 휴지통에 넣지 않습니다. 앱이 만든 업무 행만 지우고, 클라이언트 행은 `이전=…`에 남긴 값으로 되돌립니다. 응답: `{ ok:true, unlinked_client, archived_tasks }`.

### `POST /api/tasks`

요청: `{ "title": "최태영 썸네일 수정", "due": "2026-12-24", "assignee": "한별작가", "client_id": "…", "client_name": "최태영" }`

- `일정 규칙` 앞에 `[웹앱등록]`, `일정 생성 키`에 `manual:…` 기록. 클라이언트의 `업무 연결`에도 추가.

### `PATCH /api/tasks`

요청: `{ "id": "업무 페이지 ID", "status": "진행 중" }`

- 허용 상태: `대기` · `진행 중` · `검토 요청` · `수정 중` · `완료`
- `[웹앱등록]` 마커가 없는 행은 403.

연결 상태 확인: `GET /api/check` → `{ ready, items: [{ name, ok, note }] }`. 노션, 구글 키, 드라이브, 캘린더 4개를 확인만 합니다.

자동 확인: `POST /api/check` → `{ changed: { edit, date }, asks, errors }`. 드라이브의 새 편집본은 `검토 요청`으로, 캘린더에서 옮긴 앱 일정은 노션 날짜로 반영합니다. 구글 연결 키가 없으면 아무것도 하지 않습니다. 규칙은 `schedule-system/docs/05-sync-and-data-rules.md` 3-4, 10분 자동 실행은 `google/auto-check.gs`입니다.

담당자 저장 요청: `{ "id": "업무 페이지 ID", "assignee": "이름", "people": ["노션 사용자 ID"], "editor": "편집자", "start": true }`

- 보낸 칸만 바꿉니다. `people`을 비우면 이름만 `일정 규칙`에 적고 노션 `담당자` 칸은 비웁니다. `editor`는 편집 단계만 받습니다.
- `start`는 `대기`인 행만 `진행 중`으로 바꿉니다. 마커가 없는 행은 403.
- 고를 수 있는 노션 사람은 `/api/state`의 `people`입니다. 노션 API 사용자 목록에는 게스트가 나오지 않아, 업무DB `담당자` 칸에 한 번이라도 들어간 사람의 이름과 ID만 모읍니다. 새 게스트는 노션에서 한 번 배정하면 나옵니다.

날짜 저장 요청: `{ "id": "업무 페이지 ID", "due": "2026-12-30", "time": "14:00", "expected": "" }`

- `마감일`만 바꿉니다. `time`은 선택(한국 시간), `expected`는 화면이 알고 있던 현재 값입니다.
- 마커가 없는 행은 403, 이미 `완료`인 단계와 그 사이 노션에서 날짜가 바뀐 행은 409로 거부합니다.
- 업로드일은 상위 릴스 행의 `마감일`에도 같은 날짜를 넣습니다. 다른 단계의 날짜는 다시 계산하지 않습니다. 연장 등록으로 만든 회차는 화면이 저장 뒤 `/api/extend`의 `calendar`를 불러 구글 캘린더도 맞춥니다.

---

## 5. 배포 준비 — 노션 토큰 · Vercel

### 5-1. 노션 내부 통합(Internal Integration) 만들기

1. 노션 → 설정 → 연결(Connections) → 개발자 → **내 통합** → 새 통합 만들기
2. 권한(기능): **콘텐츠 읽기 / 삽입 / 업데이트**, 담당자 이름을 읽기 위한 **사용자 정보 읽기(이메일 제외)** 허용 → 저장
3. 시크릿(`ntn_…`) 복사 → 이 값이 `NOTION_TOKEN`
4. 통합에 DB 접근 권한 주기: 노션에서 `클라이언트 DB` 페이지와 `업무DB` 페이지를 열어 우측 상단 `…` → **연결(Connections)** → 방금 만든 통합 추가. (두 데이터베이스 페이지 모두 필요)

### 5-2. Vercel 무료 배포

```bash
cd schedule-app
vercel            # 미리보기 배포 (처음이면 로그인·프로젝트 이름 확인)
vercel env add NOTION_TOKEN production    # 시크릿 ntn_... 입력 (Preview·Development도 필요하면 반복)
vercel --prod     # 프로덕션 배포
```

또는 Vercel 대시보드 → **Add New → Project** → 이 폴더를 Git 저장소로 올려 Import →
**Environment Variables**에 `NOTION_TOKEN` 추가 → Deploy.
Root Directory는 이 폴더(`schedule-app`)입니다. Build Command·Install Command는 비워 두어도 됩니다(의존성 0개, 정적 `public/` + `api/` 자동 인식).

`.env.example` 참고:

| 변수 | 필수 | 설명 |
| --- | --- | --- |
| `NOTION_TOKEN` | 필수 | 노션 내부 통합 시크릿 (`ntn_…`) |
| `NOTION_CLIENT_DB_ID` / `NOTION_TASK_DB_ID` | 선택 | 기본값 = 확정된 실제 DB ID |
| `NOTION_CLIENT_DATA_SOURCE_ID` / `NOTION_TASK_DATA_SOURCE_ID` | 선택 | 기본값 = 확정된 데이터 소스 ID |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | 선택 | 구글 서비스 계정 키 JSON 전체. 넣으면 드라이브 파일 확인과 릴스 폴더·캘린더 등록이 켜진다 |
| `DRIVE_CLIENTS_FOLDER_ID` | 선택 | 기본은 이름이 `01클라이언트`인 폴더를 찾는다. 못 찾을 때만 폴더 ID를 넣는다 |
| `GOOGLE_CALENDAR_SCRIPT_ID` / `_SHOOT_ID` / `_UPLOAD_ID` / `_SHORT_ID` | 선택 | 원고·약속(촬영)·업로드·단기플젝 캘린더 ID. 단기플젝은 연결 확인만 하고 릴스 일정과 섞지 않는다 |
| `NOTION_API_VERSION` | 선택 | 기본 `2022-06-28`. 데이터 소스 API로 운영하려면 `2025-09-03` |

> 토큰만 넣으면 바로 실제 노션 쓰기가 됩니다. 토큰을 아직 넣지 않아도 앱은 `configured:false`로 안전하게 뜨고, 상단에 `NOTION_TOKEN` 안내 배너를 보여 줍니다.

### 구글 연결

> 2026-12-30 실서버에 연결됐다. 키가 없으면 드라이브·캘린더 기능은 화면에 나오지 않고 다음 달 등록도 노션에만 한다. 규칙은 `schedule-system/docs/06-google-sync.md`.

1. 구글 클라우드에서 서비스 계정을 만들고 Google Drive API와 Google Calendar API를 켠다.
2. 드라이브의 `01클라이언트` 폴더를 서비스 계정 이메일에 **편집자**로, `원고`·`약속`·`업로드`·`단기플젝` 캘린더를 **일정 변경** 권한으로 공유한다.
3. 서비스 계정 키 JSON을 Vercel 환경변수 `GOOGLE_SERVICE_ACCOUNT_JSON`에 넣고 다시 배포한다. 코드·문서·커밋·대화에는 넣지 않는다.

화면의 파일 확인은 `drive.metadata.readonly` 권한만 써서 이름·만든 날·링크만 읽는다. 폴더 만들기와 캘린더 등록은 다음 달을 등록하거나 날짜를 바꿀 때만 쓰기 권한을 쓴다.

> 연결하면 앱 주소를 아는 사람에게 파일 이름과 링크도 보이므로, 앱의 접근 보호(`schedule-system/README.md`의 D-12)를 먼저 확인한다.

### 5-3. 노션 API 버전 메모

- 기본(`2022-06-28`): `POST /v1/databases/{database_id}/query`, 페이지 생성 `parent: { database_id }`, 아카이브 `{ archived: true }`
- 선택(`2025-09-03`): `POST /v1/data_sources/{data_source_id}/query`, 페이지 생성 `parent: { type:'data_source_id', data_source_id }`, 아카이브 `{ in_trash: true }`
- `queryMarkedPages`는 필터(`rich_text.contains '[웹앱등록]'`) 결과를 JS에서 한 번 더 확인해 마커 없는 행·휴지통 행을 제외합니다.
- 429·502·503·504는 `Retry-After` 기준으로 최대 2회 재시도합니다. 업무 행 생성은 동시성 3으로 제한해 레이트 리밋을 피합니다.

---

## 6. 파일 구조

```
schedule-app/
├── api/
│   ├── state.js      GET 화면에 필요한 노션 데이터
│   ├── tasks.js      POST 할 일 추가 · PATCH 상태·날짜·담당자
│   ├── clients.js    POST 클라이언트 등록(기존 행 불러오기 포함) · GET 불러오기 후보 · DELETE 아카이브
│   ├── connect.js    노션 릴스 가져오기
│   ├── fields.js     샘플 원고 분야 관리 (공용 규칙은 _samples.js)
│   ├── drive.js      GET 드라이브 파일 찾기(읽기만)
│   ├── extend.js     다음 달 등록 · 캘린더 맞추기 · 정산 등 기록
│   ├── check.js      GET 연결 상태 · POST 자동 확인
│   └── _notion.js · _drive.js · _calendar.js · _sync.js   공용 코드
├── public/index.html 화면 · demo.js 가상 데이터
├── google/auto-check.gs  10분 자동 실행
└── vercel.json · package.json · .env.example
```

## 7. 화면 구성

- **테스트 미리보기**: 주소 끝에 `?demo=1`을 붙이면 가상 데이터로 모든 화면을 눌러 볼 수 있다(`public/demo.js`). 노션·드라이브·캘린더에는 저장되지 않는다
- 화면과 버튼은 `schedule-system/docs/00-service-blueprint.md` 2·5절과 `02-page-todo-urgent.md` 2절을 따른다. 대표님 탭은 `03-page-clients.md`, 창은 `04-modals-and-flows.md`에 있다
- 대표님 카드의 `대표님 삭제`를 코드에서는 아카이브라고 부른다
  - 아카이브는 확인 모달을 거쳐 `DELETE /api/clients`
- **`+ 클라이언트` 모달** (PR #24 기준, 실서버 반영 전): 대표님명*(칸 안 `노션에서 선택 +`) · 월 편수*(2~6, 기본 4) · 계약 시작일* · 계약 종료일*(한 달 자동 또는 직접)
  - 등록하면 대표님 행만 저장하고 바로 회차 창(정산 확인 → 날짜)으로 넘어간다. 칸과 달력 규칙은 `schedule-system/docs/03-page-clients.md` 5절
- **오류 표시**: 상단 배너(노션 오류·토큰 미설정 안내), 모달 내 오류, 토스트(성공/실패)

---

## 8. 배포 전 체크리스트

- [ ] 먼저 `NOTION_TOKEN`을 **비운 채** 배포하면 `configured:false`(빈 화면 + 안내 배너) 확인 가능
- [ ] `NOTION_TOKEN` 설정 후 → 초기 화면이 **0곳 · 0건**인지 확인 (기존 노션 행이 보이면 안 됨)
- [ ] `+ 클라이언트` 등록 → 노션 `클라이언트 DB`에 1행, `업무DB`에 `4 × 편수`행 생성 확인(두 단계로 바뀌면 업무DB 행은 회차 등록 뒤에 생긴다). 두 행 모두 `진행 요약`·`일정 규칙`에 `[웹앱등록]`이 맨 앞에 있는지
- [ ] 상태 버튼 클릭 → 노션 `작업 상태`가 실제로 바뀌는지
- [ ] 아카이브 → 클라이언트 + 생성 업무 행이 노션 휴지통으로 가고, 기존 노션 행은 그대로인지

---

## 9. 검증

모의 노션·구글 서버로 API를, 가상 데이터로 화면을 시험했다. 실제 드라이브·캘린더로는 아직 확인하지 않았다.

---

## 10. 실서버 노출 범위 · 기존 노션 릴스 (2026-12-29)

- 우선 1곳만 보인다. 환경변수 `SCHEDULE_LIVE_CLIENT_NAMES`에 이름을 쉼표로 넣어 늘리고, `*`이면 모두 보인다. 이 앱에서 새로 등록한 대표님은 목록에 없어도 보인다.
- `확인 상태`가 `계약만료`인 `[웹앱등록]` 대표님도 목록과 상관없이 대표님 탭 맨 아래 `계약만료` 묶음에 보인다. 할 일 탭에서는 화면이 숨긴다(2026-12-31).
- `노션에서 선택 +` 후보에서는 `[웹앱등록]` 표시가 있는 행을 모두 뺀다(숨김·계약만료 포함).
- 기존 노션 릴스는 `대표님` 탭의 `노션 릴스 가져오기`로 고른다. `GET /api/connect?client_id=`가 화면에 없는 릴스를 찾고, `POST /api/connect {client_id, ids}`가 표시만 덧붙인다.
