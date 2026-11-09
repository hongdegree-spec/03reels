# Reel Writer — 노션 레퍼런스로 새 최종 대본 작성

사용자가 제공한 노션 페이지의 레퍼런스 대본, 해당 클라이언트 설정과 기존 최종 원고를 읽고 새 촬영 대본을 작성한다. 기존 **최종 (A+B+C)** 토글의 **대제목·후킹·본문·CTA** 네 칸에 저장하고, 필요한 화면 자막은 같은 토글 아래 별도 영역에 둔다.

현재 방식은 **연결된 작성 에이전트 + Notion 도구 + Python 검증/변경 요청 생성기**다. 독립 실행 AI 서비스는 아니며 Python만 실행하면 대본이 생성되거나 Notion에 저장되지 않는다. 별도 토큰·유료 API·패키지 설치 없이 Python 기본 라이브러리로 작업 파일과 변경 요청을 만든다. 실제 노션 읽기·쓰기는 이미 연결된 Notion 도구로 수행한다.

## 관리 문서

- [확장 후킹 자료 28건](HOOK_RESEARCH.md) — 인스타 캡션 직접 확인8, 국내외 분석보고12, 웹/PDF 예문·원리8. `hook_research.json`을 작성기가 읽고 매체/언어를 분산해 참고한다.

- [후킹멘트 가이드·공개 영상 사례·누적 방법](HOOK_GUIDE.md) — 같은 분야 우선 선택, 공통 구조 12종, 초기 공개 전사 사례 7건. `hook_library.py`가 원문 근거·누적·선택을 검증한다.

- [기획·사실 확인 6단계](WRITING_GUIDE.md)
- [말투·문장·구조·호흡 기준](VOICE_GUIDE.md) — 사용자 추가 규칙을 별도 관리, 자동으로 작업 프롬프트에 포함
- [실행 절차](WORKFLOW.md)
- [가이드 변경 이력](GUIDE_HISTORY.md)
- [이 폴더의 에이전트 규칙](AGENTS.md)

레퍼런스를 다시 수집하지 않는다. 정책·법률·의료·세금 등 중요한 주장은 공식 근거를 확인한다. 인스타 본문·해시태그·배포자료는 이후 요청 시 확장한다.

2026-10-03 사용자가 요청한 대본·인스타 본문 연속 작성은 [content-pipeline](../content-pipeline/README.md)에서 지원한다. Python `prepare(..., include_instagram=True)`로 인스타 본문 작성 조건과 JSON 필드를 함께 준비하고, 해당 파이프라인이 별도 본문 영역의 충돌·저장 검증을 담당한다. 이 폴더의 기본 CLI 범위는 유지한다.

## 재사용

연결된 에이전트에게 이 폴더의 규칙과 노션 링크를 주면 `WORKFLOW.md`를 따라 진행한다. CLI를 직접 사용하려면 Notion `fetch` 반환 JSON을 저장한다. 도구 응답 전체 또는 그 안의 `text`를 JSON으로 해석한 페이지 객체를 모두 받을 수 있다.

```sh
cd /Users/cindy/Project/03reels/reel-writer

python3 reel_writer.py prepare \
  --page page-before.json \
  --context client.json \
  --context prior-parent.json \
  --context prior-script.json \
  --out runs/새작업

# 에이전트가 prompt.md를 읽고 draft.json을 작성한 뒤,
# 대상을 다시 fetch하여 page-current.json으로 저장한다.
python3 reel_writer.py plan \
  --base page-before.json --page page-current.json \
  --draft runs/새작업/draft.json --out update-payload.json

# update-payload.json을 연결된 Notion update-page 도구 입력으로 전달한다.
# 저장 후 다시 fetch하여 page-after.json으로 저장한다.
python3 reel_writer.py verify \
  --before page-current.json --after page-after.json \
  --draft runs/새작업/draft.json --payload update-payload.json \
  --out verification.json
```

`--heading '## 최종'`으로 다른 정확한 토글 제목을 지정할 수 있다. 현재 파서는 최종 토글 안에 직접 있는 두 열 표 하나와 항목/대제목/후킹/본문/CTA 순서를 지원한다. 다른 형식·중복 토글·불완전 읽기는 임의로 고치지 않고 중단한다. 클라이언트는 현재 테스트 DB와 같은 이름 문자열 속성을 지원하며 관계형 속성의 자동 해석은 포함하지 않는다.

기존 칸은 명시적인 교체 범위 없이 변경하지 않는다. 예를 들어 본문만 고치는 요청은 다른 세 칸을 그대로 두고 `--replace-fields 본문`을 사용한다. 기존 화면 자막 수정은 `--replace-screen-captions`를 지정한다. 이 옵션은 사용자의 요청 범위를 반영하는 것으로 매번 별도 승인 질문을 요구하지 않는다.

재실행은 새로운 실행 폴더를 사용한다. `prepare`는 작성 중인 작업 파일을 덮어쓰지 않는다. `plan`은 작성 중 최종 표·클라이언트·주제가 변경되면 중단하고, 표 밖의 새 사용자 메모는 보존한다. 실제 쓰기 직전 재조회와 정확한 old_str 비교로 충돌을 줄이지만 Notion MCP에 원격 원자적 버전 잠금이 없으므로 완전한 동시 편집 방지를 보장하지는 않는다.

기록은 `runs/<페이지ID>/<실행ID>/`에 저장한다. 클라이언트 설정·대본이 들어가므로 Git 제외한다. 승인 기록·말투 근거·사실 확인·기준일·추정·미확인·개별 수정 이유를 `draft.json`의 `analysis`에 구분한다. 저장 결과는 `written_unapproved`이며 클라이언트 승인이나 작업 완료 상태로 바꾸지 않는다.

## 검증

```sh
python3 -m unittest -v
```

테스트는 표 보존, 클라이언트 혼입, 사용자 편집 충돌, 부분 수정, 자막 분리·수정 보호, 두 가이드의 프롬프트 적용과 재조회 검증을 확인한다. 실제 노션 실행 기록은 완료 후 [TEST_REPORT.md](TEST_REPORT.md)에 남긴다.
