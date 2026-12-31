# schedule-app — 3자 공용 수정 규칙 (신디 · 클로드 · ChatGPT/Codex)

> 홍프로듀싱 스케줄·할일 웹 앱 (`hongdegree-spec/03reels` 저장소의 `schedule-app/` 폴더).
> 배포: **Vercel 무료(Hobby)** · Root Directory `schedule-app` · `main` 브랜치 push 시 자동 배포.
> 기준 문서: `../schedule-system/docs/00-service-blueprint.md` · 기능별 동작은 `../schedule-system/docs/`의 `02-todo-tab/`·`03-clients-tab/`·`04-common-popups/` · 아직 정하지 않은 것은 `../schedule-system/README.md` 6절

## 1. 브랜치 규칙 — `main` 직접 push 금지
- 작업 주체별 브랜치 접두어를 쓴다: `pickle/…`(신디) · `claude/…`(클로드 코드) · `codex/…`(ChatGPT Codex).
- `main`에는 PR 병합으로만 들어간다. 어떤 도구도 `main`에 직접 push하지 않는다.
- `main` 병합 = 운영(Vercel Production) 자동 배포. 병합 전에 PR에서 diff를 확인한다.

## 2. PR 규칙 — PR 1개 = 요청 1개
- 요청 1건당 PR 1개만 만든다. 여러 요청을 한 PR에 섞지 않는다.
- PR 제목: `[신디|클로드|코덱스] 요청 요약`. 본문에 바뀐 파일·확인 방법·화면 영향을 적는다.
- 같은 파일을 동시에 고치는 작업이 겹치면 PR을 나중에 올린 쪽이 최신 `main`을 rebase하고 충돌을 푼다.

## 3. `api/` 수정 시 — 사용자 확인 후 배포
- `api/`(노션 읽기·쓰기, 상태 변경, 삭제)를 바꾸는 PR은 **사용자(홍홍쓰) 확인을 받은 뒤에만 병합**한다.
- 확인 전에는 PR만 열어 두고 병합·배포하지 않는다.
- 확정한 기획을 바꿔야 하면 먼저 신디의 확인을 받는다. 기준은 `../schedule-system/docs/00-service-blueprint.md`다.
- 노션 기존 행 보호 규칙(`[웹앱등록]` 마커 행만 조회·수정, 마커 없는 행 403)을 깨는 변경 금지.

## 4. 비밀값·고객자료 — 커밋 금지
- 토큰·키·비밀번호(`NOTION_TOKEN`, `ntn_…`, `.env`, `.env.*`)를 코드·문서·커밋에 넣지 않는다. `.env.example`의 빈 칸만 둔다.
- 고객 실명·계약 금액·연락처·대본·CSV·노션 내보내기 파일을 이 폴더에 넣지 않는다.
- 비밀값은 Vercel 프로젝트 환경변수(Vault)에만 둔다. 커밋 전 `git diff --cached`로 비밀값 0건을 확인한다.

## 5. 폴더 구조와 실행
- `public/index.html` — 프론트 한 파일(정적).
- `api/state.js` · `tasks.js` · `clients.js` · `connect.js` · `fields.js` · `drive.js` · `extend.js` · `check.js` — Vercel Serverless Functions. 공용 헬퍼는 `_notion.js` · `_samples.js` · `_label.js`(업무DB `클라이언트` 태그) · `_rename.js`(이름 수정) · `_folder.js` · `_drive.js` · `_calendar.js` · `_sync.js`.
- `public/demo.js` — 가상 데이터 미리보기. `google/auto-check.gs` — 10분마다 자동 확인을 부르는 구글 스크립트.
- `vercel.json` — `outputDirectory: public`, 함수 maxDuration 설정.
- 외부 npm 의존성 0개. 로컬 확인은 `npx vercel dev` (Vercel CLI), 환경변수는 `.env.local`(커밋 금지).
- **기준 원본은 `main`이다.** 다른 위치(로컬 `work/` 폴더 등)의 사본을 이 폴더에 덮어쓰지 말고, 바뀐 파일만 PR로 올린다.
