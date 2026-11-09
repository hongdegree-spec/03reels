# Script Extractor

**다른 기능에서 링크 → 텍스트 추출을 재사용하려면 [추출기 사용·연동 가이드](EXTRACTION_GUIDE.md)를 따른다.** `extract_reel.py`의 호출 방법, 실행 환경, 반환값을 설명하며 결과 저장 방식은 호출하는 기능에서 정한다.

## 주제별 노션 레퍼런스 수집

우선 결과 저장 대상은 [주제별 릴스 레퍼런스 DB](https://app.notion.com/p/ab2f87f93d32491297db878f31e4a1b7)입니다. **한 제작 주제당 한 페이지**를 만들고, 그 안에 여러 레퍼런스를 정리합니다. [옷장 정리 샘플](https://app.notion.com/p/3ed5fe85ea4d81b3a7e7d7f0373e0a32)은 가상 레퍼런스 2개가 들어 있는 실제 노션 페이지입니다. 수치·본문·대본·분석은 저장 형식 예시입니다.

상단에는 관련 검색어·링크 목록과 수집 조건을, 아래에는 각 레퍼런스의 접기/펼치기 영역을 둡니다. **왼쪽 표에는 계정·게시일·지표·출처와 캡션 원문 전체**, **오른쪽 대제목·후킹·본문·CTA 표에는 음성 대본 원문**을 넣습니다. 요약·후킹 분석·구조 분석은 두 표 아래 `요약·분석` 영역에 분리합니다. 음성 구간을 확인하지 못하면 전체 추출문을 본문 칸에 보존합니다. 키워드·해시태그·문장·내용 순서를 요약으로 바꾸지 않습니다. 검증 규칙은 [reference_text.py](reference_text.py)와 [추출 가이드](EXTRACTION_GUIDE.md)에 있습니다. 50만 이상에는 별표를 붙이고 DB에 개수도 표시합니다. 원고 합성은 이번 기능에 포함하지 않습니다.

```sh
cd /Users/cindy/Project/03reels/script-extractor
.venv/bin/python reference_collector.py login
# 서로 다른 검색어를 같은 제작 주제로 묶기
.venv/bin/python reference_collector.py search keyword '옷장 정리' --topic '옷장 정리'
.venv/bin/python reference_collector.py search hashtag '옷장정리' --topic '옷장 정리'
.venv/bin/python reference_collector.py run --limit 5
# 저장 요청 JSON만 생성
.venv/bin/python notion_export.py --topic '옷장 정리'
# 가상 샘플 JSON 생성 (Instagram 요청 없음)
.venv/bin/python notion_export.py --sample --topic '옷장 정리'
# NOTION_TOKEN 설정 후 실제 노션 저장
.venv/bin/python notion_export.py --topic '옷장 정리' --sync
```

샘플은 채팅에 연결된 Notion 도구로 실제 저장했습니다. Python 직접 동기화에는 별도 `NOTION_TOKEN` 환경변수와 해당 API 연결의 DB 접근 권한이 필요합니다. 토큰을 소스나 채팅에 넣지 마세요. 채팅 인증을 Python에서 재사용하지 않습니다. `notion_config.json`의 `topic_data_source_id`가 새 저장 대상입니다.

검색 시 `--topic`을 생략하면 검색어를 제작 주제로 사용합니다. 직접 URL 등록에는 `add --topic '옷장 정리' '실제 릴스 URL'`을 사용합니다. 저장 대상은 해당 제작 주제가 등록된 결과 중 실행일 기준 최근 1년·조회수 30만 이상인 항목입니다. AI가 추론하는 `topic`과 수집 묶음인 `collection_topic`은 별개입니다. 같은 링크를 다른 주제로 다시 등록해도 다운로드 큐는 하나이며 주제 목록을 추가합니다. 과거 주제 미지정 항목은 해당 주제로 링크를 다시 등록하면 원래 결과를 유지하면서 주제만 추가합니다.

`--sync`는 주제 키로 원격 페이지를 찾아 생성 또는 갱신합니다. 본문에서 ‘릴스 수집 결과’ 자동 영역만 교체하며 밖의 사용자 원고·메모는 유지합니다. 자동 영역 안의 수동 편집은 재갱신 시 덮어씁니다. 자동 영역이 없거나 중복되거나 페이지를 완전히 읽지 못하면 중단합니다. 한 주제 페이지는 현재 로컬 큐의 해당 주제 결과로 재작성되므로 같은 주제에는 같은 로컬 저장소를 사용하세요. 기본 JSON 출력 경로는 마지막 실행으로 갱신됩니다.

샘플과 실제 결과는 별도 주제 키로 구분합니다. 실제 DB는 고유 키를 강제하지 않으므로 다른 컴퓨터의 동시 실행에 의한 중복은 보장할 수 없습니다. 같은 로컬 폴더에서는 동기화 잠금이 작동합니다. 원격 중복 키·HTTP 오류가 발생하면 자동 재전송하지 않고 중단합니다. 오디오·자막은 경로만 표에 저장하며 노션 첨부 업로드는 포함하지 않습니다. 기존 영상별 샘플 DB와 CSV/SQLite는 보존했습니다.

변경 파일: `notion_topics.py`(주제 페이지 렌더링·갱신), `notion_export.py`(주제별 저장 CLI), `reference_collector.py`(제작 주제 등록), `notion_config.json`, `notion_topic_samples.json`, `test_notion_topics.py`.

검증: 자동 테스트 **21개 통과**. 실제 Notion 도구로 한 페이지에 두 레퍼런스의 접기 영역·두 열 표를 저장하고 재조회했습니다. Python REST 직접 동기화는 모의 응답으로 검증했으며 사용자 토큰을 통한 실제 실행은 아직 검증하지 않았습니다. 샘플 페이지의 오래된 콘텐츠와 30만 미만 항목은 형태 참고이며 새 수집 결과에는 포함하지 않습니다.

API 참고: [페이지 생성](https://developers.notion.com/reference/post-page), [페이지 Markdown 갱신](https://developers.notion.com/reference/update-page-markdown), [요청 제한](https://developers.notion.com/reference/request-limits).

## 기존 음성 추출

Extracts the caption and spoken words from a publicly accessible Instagram Reel. It uses `yt-dlp` for Reel metadata/audio and runs `faster-whisper` locally, so transcription does not consume API tokens.

## Run

```sh
python3 -m pip install -r requirements.txt
python3 extract_reel.py 'https://www.instagram.com/reel/REEL_ID/'
```

The first run downloads the Whisper `base` model. Choose a larger model for potentially better accuracy with `--model small` or `--model medium`; larger models need more disk space and processing time. Results are printed as JSON with `caption` and `transcript` fields.

## Batch queue

Add one public Reel URL per line to `urls.txt`, then run `python3 queue_runner.py`. Successful results are stored as JSON files under `results/`; completed items are skipped on later runs, failed URLs stay in the queue for retry, and failures are appended to `results/failures.jsonl`. The queue is never rewritten or cleared. Once Notion is connected, unsynced results are retried without downloading or transcribing the Reel again.

On macOS, a user LaunchAgent can run the queue at login and every five minutes. This is only a Reel extraction worker; autonomous development and Notion task tracking live separately in `../auto-dev-agent/`.

## Notion feature history

Private or login-gated Reels are not supported in this initial version. Instagram may also restrict access to public Reels.

## Test

```sh
python3 -m unittest -v
```
# 인스타 릴스 레퍼런스 수집 MVP

## 환경과 설치

이 폴더에서 실행합니다. Python 3.13, macOS, 설치된 Google Chrome을 사용합니다.

```sh
cd /Users/cindy/Project/03reels/script-extractor
python3 -m venv .venv  # 가상환경이 없는 새 환경에서만
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python reference_collector.py doctor
```

패키지: `playwright`(브라우저 검색·직접 로그인), `yt-dlp`(메타데이터·다운로드), `faster-whisper`(로컬 음성 인식), `imageio-ffmpeg`(동봉 FFmpeg로 WAV 변환). SQLite, CSV, HTTP 클라이언트는 Python 기본 라이브러리입니다. Chrome이 설치되어 있으므로 Playwright Chromium 추가 다운로드는 필요하지 않습니다.

## 1. 직접 로그인

```sh
.venv/bin/python reference_collector.py login
```

열린 별도 Chrome에서 사용자가 Instagram 로그인과 필요한 인증을 직접 수행한 뒤 터미널에서 Enter를 누릅니다. 비밀번호를 프로그램에 입력하지 않습니다. 전용 브라우저 프로필과 다운로드용 쿠키를 `collector-data/`에 로컬 저장합니다. 이 폴더는 세션을 포함하므로 공유하지 마세요. 폴더 권한 700, 쿠키 파일 권한 600으로 설정하고 Git 제외 항목에 등록했습니다.

## 2. 검색 링크 수집

```sh
.venv/bin/python reference_collector.py search keyword '홈트' --pages 3
.venv/bin/python reference_collector.py search hashtag '홈트' --pages 3
.venv/bin/python reference_collector.py search account '계정명' --pages 3
```

브라우저 검색 결과를 확인하고 필요하면 릴스 탭을 선택한 뒤 터미널에서 Enter를 누릅니다. 현재 화면의 릴스 링크를 저장하고 제한된 횟수만 스크롤합니다. `--pages`는 스크롤 수집 횟수입니다. 검색 UI와 결과는 Instagram이 제공하는 범위에 따르며 전체 검색·정렬·누락 없는 수집은 보장하지 않습니다. 키워드/해시태그 페이지가 작동하지 않으면 브라우저에서 직접 원하는 검색 결과로 이동한 뒤 Enter를 누르세요. `/reel/`, `/reels/` 링크만 수집하며 `/p/` 링크의 영상 판별은 이번 MVP 범위에서 제외됩니다.

검색 없이 직접 링크를 등록할 수도 있습니다.

```sh
.venv/bin/python reference_collector.py add --topic '옷장 정리' 'https://www.instagram.com/reel/실제ID/'
```

## 3. 조건 확인 → 오디오·자막 추출

```sh
# 먼저 메타데이터만 확인
.venv/bin/python reference_collector.py run --metadata-only --limit 5
# 통과한 항목의 음성·자막 추출
.venv/bin/python reference_collector.py run --limit 5
```

한국 날짜 기준 실행일로부터 최근 1년(경계일 포함), 조회수 300,000 이상인 항목만 결과 CSV에 포함합니다. 500,000 이상은 `highlight=True`로 표시합니다. 조회수/게시일을 얻지 못하면 `review`로 보류하며 0이나 추정 조회수로 대체하지 않습니다. 좋아요·댓글도 미공개이면 빈 값입니다. 업로드 날짜가 제공되면 그 날짜를 사용하고 timestamp만 있으면 한국 시간으로 변환합니다.

통과한 항목은 `collector-data/media/릴스ID/`에 원본 다운로드, `audio.wav`, `subtitles.srt`, `transcript.txt`를 저장합니다. 첫 음성 추출 시 Whisper 모델이 다운로드됩니다. SRT는 음성을 인식해 생성하는 자막입니다. 영상에 삽입된 텍스트 OCR이나 원본 자막 트랙 추출은 포함하지 않습니다.

## 4. AI 분석

로컬 Ollama를 별도로 설치·실행하고 원하는 한국어 지원 모델을 준비한 뒤 실행합니다. 예시 모델명은 실제 설치한 모델명으로 바꿀 수 있습니다.

```sh
ollama pull qwen2.5:7b
.venv/bin/python reference_collector.py run --ai-model qwen2.5:7b --limit 5
```

Ollama가 실행되지 않았다면 먼저 `ollama serve`를 별도 터미널에서 실행합니다. Ollama와 모델은 자동 설치하지 않습니다. 모델 용량과 메모리 요구량은 선택한 모델에 따라 달라집니다.

본문·음성 대본으로 후킹(`hook`), 주제(`topic`), 대본 구조(`structure`), CTA(`cta`)를 한국어 JSON으로 분석합니다. 영상 화면은 분석하지 않습니다. `--ai-model`을 생략하면 `media_done` 상태로 남겨 나중에 분석합니다. 모델 응답 필드를 검증하고 실패하면 추출 완료 상태를 보존합니다.

## 5. 중단·재실행·내보내기

```sh
.venv/bin/python reference_collector.py status
.venv/bin/python reference_collector.py run --retry --limit 5
.venv/bin/python reference_collector.py export
```

Ctrl+C로 중단합니다. 같은 명령으로 실행하면 저장된 단계부터 이어갑니다. 실패·조회수 미확인 항목은 `--retry`로 명시적으로 다시 확인합니다. 완료 항목은 반복 처리하지 않습니다. 공유 파라미터와 `/reels/` 경로를 정규화한 링크를 SQLite 기본키로 사용해 중복을 제거합니다.

기본 작업 간격은 45~60초이며 `--delay`는 최소 30초입니다. 한 번의 실행은 기본 10개로 제한합니다. 브라우저 로그인/챌린지/제한 문구와 401·403·429를 감지하면 멈추고, 다운로드 단계는 모든 오류에서 해당 실행을 멈춥니다. 자동 우회·자동 무한 재시도는 없습니다. 수집 속도를 낮추더라도 계정 제한 방지를 보장할 수 없습니다. 제한이 발생하면 즉시 반복 실행하지 말고 사용자가 브라우저 상태를 확인한 뒤 나중에 재개하세요.

저장 파일:

- `collector-data/references.csv`: 조건 통과 항목, Excel 호환 UTF-8 BOM
- `collector-data/queue.csv`: 보류·제외·실패까지 포함하는 전체 작업 현황
- `collector-data/references.json`: 전체 상태·분석 레코드, 추후 Notion 어댑터 입력
- `collector-data/references.sqlite3`: 중복 방지와 단계별 재실행의 원본 저장소

상태는 `pending → accepted → media_done → done`입니다. 조건 미달은 `excluded`, 조건 미확인은 `review`, 메타데이터 조회 실패는 `failed`입니다. AI/미디어 단계 실패는 마지막 성공 상태와 `error`를 보존합니다. CSV에는 링크, 계정명, 게시일, 조회수, 좋아요, 댓글, 본문, 강조 여부, 추출 파일 경로, 대본, 분석 결과, 검색 출처, 오류를 저장합니다. CSV 수식 실행 방지를 위해 위험한 문자로 시작하는 텍스트에는 작은따옴표를 붙입니다. JSON/SQLite의 원문은 유지됩니다.

Notion 저장은 상단의 `notion_export.py`로 실행합니다. 주제별 DB를 우선 결과 저장 대상으로 사용하며 CSV와 SQLite는 로컬 보조 저장소입니다.

## 검증

```sh
.venv/bin/python -m unittest -v
.venv/bin/python -m pip check
```

9개 자동 테스트: 기존 추출·큐, 날짜/조회수 경계값, 미확인 보류, 링크 정규화·중복 제거, SQLite 재실행, CSV 한글·수식 보호, 오류 시 중단·재시도, SRT 시간 형식, AI 응답 검증. 실제 Chrome 로컬 페이지 링크 추출과 동봉 FFmpeg WAV 생성도 확인했습니다. Instagram 로그인 후 실제 검색·메타데이터 확보·다운로드와 실제 Whisper/Ollama 추론은 사용자의 로그인과 모델 준비 후 확인해야 합니다. 자동 테스트의 서비스 응답은 모의 응답이며 실제 Instagram 동작 검증을 대체하지 않습니다.

참고 문서: [Playwright 영구 브라우저 프로필](https://playwright.dev/python/docs/api/class-browsertype), [yt-dlp 메타데이터·다운로드](https://github.com/yt-dlp/yt-dlp), [Ollama 구조화 출력](https://ollama.com/blog/structured-outputs).
