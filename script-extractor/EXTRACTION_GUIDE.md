# 릴스 링크 → 텍스트 추출 사용법

## 2026-11-11 브라우저에서 확보한 원본 파일 인계

공개 URL 다운로드 오류는 Whisper 오류와 구분한다. 현재 연결된 기존 업무 브라우저의 정상 다운로드 기능으로 실제 확보한 영상은 같은 `batch_extract.py → extract_reel.py`에 명시적 `local_media` 입력으로 넘길 수 있다. 다운로드 실패 시 이 경로로 자동 전환하지 않으며 로그인·접근 거부를 우회하지 않는다. 별도 브라우저 API·계정·쿠키 전달은 추가하지 않았다.

manifest의 해당 `{code,url}`에 `local_media:{url,path,sha256,caption,caption_source,observed_at}`를 붙인다. `url`은 항목 URL과 정확히 같아야 하며, 60MiB 이하의 실제 파일·SHA256·비어 있지 않은 전체 캡션·캡션 출처·시간대 포함 관찰 시각을 검증한 뒤 기존 ASR을 실행한다. 로컬 파일 입력에서는 URL 다운로드를 호출하지 않는다. 브라우저의 전체 캡션 복사 기능을 사용하고 접근성 화면의 잘린 미리보기를 전문으로 넣지 않는다. 원본 파일은 삭제하지 않는다.

이 결과의 `caption_state=full_browser_caption`은 브라우저에서 확보한 캡션이다. `full_description`(yt-dlp description)과 구분하며 출처·관찰 시각 없이는 coverage를 통과하지 못한다. 캡션만 있거나 ASR 실패·빈 전사인 경우의 기존 차단은 유지한다. 실제 ASR이 빈 결과를 반환했을 때만 `no_speech_detected`로 기록한다.

기존 실패 체크포인트는 덮어쓰지 않는다. 명시적 복구 지시로 새 입력을 확보한 경우 새 실행 폴더에 원래 실패 경로와 파일·출처 영수증을 연결한다. 과거 성공 전사는 같은 URL·영상 SHA256·실제 segments와 원문 일치를 확인해 재사용하고 당시 품질 경고와 원문을 보존한다. 이 인계는 전체 적격 목록·전사 정확성·주제 승인·원고 저장 검증을 대신하지 않는다.

## 2026-11-10 원고 조사에서 필수 실행

Work 미연결과 음성 추출은 독립 단계다. 검색은 추가 질문 없이 로컬 Chrome으로 전환하고, 확보한 전체 적격 URL은 `content-pipeline/research.py`의 `extract_corpus`가 기존 `.venv/bin/python script-extractor/batch_extract.py`로 실행한다. manifest에는 `items:[{code,url}]`, `delay:30` 이상, `model`, `language`, `item_timeout:300`을 사용한다. 결과는 실행별 `corpus.json`에 보존하며 전사 성공·실제 ASR 무음·캡션 완전성과 같은 URL을 검증한 체크포인트만 재사용한다.

캡션만 확보/추출 실패/음성 미실행은 완료가 아니다. `reference_text.extraction_complete`와 `research.corpus_coverage`로 전체 후보를 검사한다. 실패 원문·성공 원문을 보존하고 기존 실패/접근 차단 체크포인트는 자동 재시도하지 않는다. 단순 미실행 항목은 정상 배치에서 실행한다. 전체 원문 검증 전 주제 선정·작성·저장을 차단하며, 접근 제한을 우회하지 않는다. 추출 성공은 ASR 정확성·직접 청취 검증을 뜻하지 않는다.

다른 기능에서 릴스 링크를 확보한 뒤 `extract_reel.py`의 `extract_reel()`을 호출하면 게시물 본문과 음성 대본을 받을 수 있다. 추출 결과의 저장 여부·형식·위치는 호출하는 기능에서 정한다.

## 1. 사용할 파일

- **구현:** [`extract_reel.py`](extract_reel.py)
- **호출 함수:** `extract_reel(url, model_name="base")`
- **실행 환경:** `script-extractor/.venv/bin/python`
- **설치 목록:** [`requirements.txt`](requirements.txt)

링크 한 개의 텍스트만 추출할 때는 위 함수를 직접 사용한다. `queue_runner.py`는 결과 파일 저장을 포함하는 별도 실행기이므로 이 연동에는 필요하지 않다.

## 2. 실행 환경 준비

이 프로젝트에는 이미 가상환경과 패키지가 설치되어 있다. 새 환경에서만 다음을 실행한다.

```sh
cd /Users/cindy/Project/03reels/script-extractor
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

로컬 `faster-whisper`를 사용하며 OpenAI API 키·구독이 필요하지 않다. 처음 사용하는 모델은 다운로드 후 로컬 캐시에 보관된다. `requirements.txt`의 `av<19`는 현재 Whisper의 오디오 디코딩 호환성을 위한 조건이다.

## 3. 터미널에서 링크 한 개 테스트

`script-extractor` 폴더에서 실행한다.

```sh
.venv/bin/python extract_reel.py 'https://www.instagram.com/reel/Dd6BI6TBYto/'
```

본문·대본 등을 터미널에 JSON 형태로 출력한다. 이 명령 자체는 결과 JSON 파일을 저장하지 않는다. 실패하면 표준 오류에 `error: ...`를 출력하고 종료 코드 1을 반환한다.

모델을 바꿔 비교하려면 다음처럼 실행한다.

```sh
.venv/bin/python extract_reel.py 'https://www.instagram.com/reel/Dd6BI6TBYto/' --model small
```

기본값은 `base`다. 큰 모델은 다운로드 용량과 처리 시간이 늘어날 수 있으며, 정확도는 실제 결과를 확인해야 한다.

## 4. 다른 기능의 Python 코드에서 호출

같은 폴더에 있는 코드에서는 바로 import한다.

```python
from extract_reel import extract_reel

result = extract_reel(reel_url, model_name="base")
caption = result["caption"]        # 게시물에 작성된 본문
transcript = result["transcript"]  # 음성에서 인식한 대본
# caption, transcript를 다음 기능의 입력으로 전달한다.
```

다른 폴더의 기능에서 사용할 때는 추출기 폴더를 import 경로에 추가한다. 예를 들어 `03reels/other-feature/main.py`에서는 다음처럼 쓴다.

```python
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(project_root / "script-extractor"))

from extract_reel import extract_reel


def get_reel_text(reel_url: str) -> dict[str, str]:
    return extract_reel(reel_url, model_name="base")
```

`03reels` 폴더에서 `script-extractor/.venv/bin/python other-feature/main.py`로 해당 코드를 실행하면 설치된 추출기 패키지를 함께 사용할 수 있다. `other-feature/main.py`는 연동 예시 경로이며 실제로 생성된 파일은 아니다. 프로젝트 구조가 다르면 `project_root`를 맞춘다.

## 5. 입력·반환값·오류 처리

입력은 공개 Instagram 릴스 또는 게시물 URL 한 개다. `/reel/ID/`, `/reels/ID/`, `/p/ID/` 형태를 지원하며 공유 쿼리가 붙은 링크도 사용할 수 있다. 게시물에 영상·오디오가 없는 경우 다운로드 도구의 오류를 그대로 전달한다. 검색어로 링크를 찾는 기능은 호출 전에 별도로 수행한다.

일괄 추출기는 `language="ko"`, `allow_partial=True`를 전달할 수 있다. 음성 인식만 실패하면 확보한 캡션과 `speech_quality.state="speech_failed"`를 반환하며, 다운로드·접근 제한은 부분 성공으로 숨기지 않는다. 기본 호출은 음성 인식 오류도 예외로 전달한다. 같은 프로세스에서는 같은 크기의 Whisper 모델을 재사용한다.

반환값은 파일이 아닌 Python 딕셔너리다.

| 키 | 형식 | 의미 |
| --- | --- | --- |
| `url` | 문자열 | 입력한 원본 링크 |
| `title` | 문자열 | 다운로드 도구가 제공한 제목, 없으면 빈 문자열 |
| `caption` | 문자열 | 게시물 본문, 없으면 빈 문자열 |
| `caption_state` | 문자열 | `full_description`: 다운로드 메타데이터의 description 원문, `description_empty`: 명시적으로 빈 description, `description_unavailable`: 필드 누락/null |
| `transcript` | 문자열 | 인식한 음성을 이어 붙인 대본, 인식된 내용이 없으면 빈 문자열 |

음성 대본은 원문 인식 결과이며 요약·교정·화면 글자 OCR은 포함하지 않는다. `segments`에 인식 구간·시간·신뢰도 값을, `speech_quality`에 모델·언어·경고를 별도 반환한다. 한국어 카드명·숫자 등은 오인식할 수 있다.

2026-11-09: `caption_state`를 반환하여 기존 `content-pipeline/research.py`의 coverage 검사와 연결했다. description 누락/null은 빈 게시글 확인으로 처리하지 않는다. `full_description`은 다운로드 응답의 원문 확보 상태이며, 브라우저 화면과의 독립 대조·의학 주장 검증·Work 브라우징 실행을 뜻하지 않는다. 단절된 문장 등 원문 이상은 별도 검수에서 보류한다.

### 원문을 노션에 정리하는 규칙 (2026-10-03 사용자 지시)

레퍼런스 분석 토글에서 **왼쪽 `릴스 본문(원문)`은 `caption` 전체**, **오른쪽 표는 `transcript` 원문**을 저장한다. 캡션의 키워드·해시태그·이모지·줄바꿈과 음성의 문장·내용 순서를 그대로 유지한다. 추출 원문은 교정하거나 요약으로 대체하지 않는다. 요약·구조 분석·활용 이유는 좌우 표 아래 `요약·분석` 영역에 별도로 정리한다.

오른쪽은 기존 대제목·후킹·본문·CTA 네 칸을 유지한다. `reference_text.speech_sections()`는 검토된 `speech_sections` 네 칸을 순서대로 이어 붙였을 때 전체 `transcript`와 정확히 일치하는지 검사한다. 원문에 없는 제목이나 AI 분석 문장을 넣으면 실패한다. 구간을 확인하지 못한 기본 경로는 전체 음성 원문을 본문 칸에 저장하고 나머지는 비운다. `title`은 다운로드 메타 제목이므로 왼쪽 정보에만 쓴다.

```python
from reference_text import speech_sections

original = {'caption': '게시물 본문 전체 #키워드', 'transcript': '첫 문장. 설명 문장. 저장하세요.'}
original['speech_sections'] = {
    '대제목': '',
    '후킹': '첫 문장. ',
    '본문': '설명 문장. ',
    'CTA': '저장하세요.',
}
right_table = speech_sections(original)  # 원문 수정·누락·중복이 있으면 ValueError
```

공유 원문 검증은 `reference_text.py`, 주제별 노션 정리는 `notion_topics.py`, 원고작성 연속 실행은 `../content-pipeline/delivery.py`에서 사용한다. 원문 확보가 안 되었으면 미확보 상태를 표시하며 캡션·요약을 음성 대본으로 대신하지 않는다. 최종 대본 작성에는 원문 문장/구성 및 캡션 키워드와 별도 분석을 함께 전달한다.

잘못된 URL, 다운로드 실패, 모델 로딩·음성 인식 실패는 예외로 전달된다. 호출하는 기능에서 실패 여부와 재시도 정책을 정한다. 실패를 빈 대본으로 바꾸지 않는 것이 좋다. 로그인·접근 제한 때문에 공개 링크도 실패할 수 있으며, 현재 함수는 로그인 세션을 전달받지 않는다.

## 6. 로컬 파일 처리

`링크 → 메타데이터·오디오 다운로드 → 로컬 Whisper 인식 → 딕셔너리 반환` 순서로 동작한다.

- 다운로드한 오디오 또는 영상은 Mac의 `script-extractor-` 접두사 임시 폴더에 들어간다.
- 정상 완료 또는 일반적인 예외 발생 시 임시 폴더를 삭제한다. 강제 종료 시에는 남을 수 있다.
- 재사용하는 Whisper 모델 캐시는 유지된다.
- `extract_reel()`은 결과 파일·DB·Notion에 저장하지 않는다. 저장 위치는 호출자가 정하되 원문 보존·노션 좌우 배치 규칙은 위 절차를 따른다.
- 호출은 완료될 때까지 기다리는 방식이며, 같은 프로세스에서 같은 모델을 재사용한다. `batch_extract.py`는 전체 후보를 최소 30초 간격으로 처리하고 원문·실패 상태를 항목별 저장한다. 자동 접근 우회/재시도는 하지 않는다.

## 실제 검증 기록

2026-10-02, 위 카드고릴라 링크로 `base` 모델을 사용해 본문·음성 대본 반환을 확인했다. 수정 후 실행은 약 34초였으며 모든 실행의 속도를 보장하는 수치는 아니다. 대본에는 카드명·숫자 오인식이 많았다. 수동 검증용 JSON은 폴더 정리 시 삭제했다. 당시 이후 연동의 저장 규칙은 정하지 않았다.

2026-10-03 후속 지시로 위 원문 보존·배치 규칙을 구현했다. 주제 저장/원문 검증 관련 11개, 연속 실행 관련 25개 테스트가 통과했다. 이미 확보한 공간메이트 세탁실 대표 3개의 캡션/음성 원문을 실제 노션 좌우 표에 저장하고, 별도 요약·분석 영역 및 기존 원고·본문·열 너비 보존을 재조회로 확인했다. 자세한 기록은 [연속 실행 시험 보고서](../content-pipeline/TEST_REPORT.md)에 있다.

2026-10-05: 전체 후보 선행 추출, 모델 재사용·beam_size=5·선택 언어, 구간별 품질 기록을 추가했다. 실제 연속 실행 결과는 content-pipeline/TEST_REPORT.md에 별도 기록한다. 원문을 교정하지 않으며 ASR 품질은 사람 검증과 다르다.

노션이 U+2028 특수 줄바꿈을 제거하는 것을 릴스10 실제 저장에서 확인했다. 원문 필드는 그대로 보존하고 노션 표시에는 해당 줄바꿈을 유지하는 표현으로 바꾼다. 영향을 받는 보관본에는 원래 Unicode 문자열을 복원할 수 있는 ASCII JSON도 함께 저장·재조회 검증한다. 대표 원문 표는 같은 표시 함수를 사용한다.

2026-10-08 최태영 릴스28 원문 저장에서 Notion이 U+200B zero-width space 7개를 제거한 실제 응답을 확인했다. 표시용 문자열에서만 해당 문자를 제외하고 원본 caption/transcript는 수정하지 않는다. 같은 보관 항목에 원래 문자를 복원할 수 있는 ASCII JSON을 추가해 네이티브 재조회를 검증했다. 이모지·문자 연결에 쓰이는 U+200C/U+200D는 유지한다. 원문 보존 검사8개와 파이프라인157개 통과.
