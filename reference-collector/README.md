# 릴스 레퍼런스 수집

개발 위치: `03reels/reference-collector`.

검색어 자동 탐색·반응 비교 → 2차 조건 통과 레퍼런스 수집 → 전체 캡션·음성 확보 → 실용 정보 분석·세부 주제 비교 → 대표 선정·노션 정리.

특정 소재를 고정하지 않으며, 자료가 부족하면 소재 범위를 넓히고 타깃에 맞는 활용 포인트를 추가합니다.

- [개발 규칙](AGENTS.md)
- [개발 기획](DEVELOPMENT_PLAN.md)

`search_two_stage.py`의 검색·1차/2차 수집과 `content_manifest()`의 전체 후보 전달을 구현했습니다. 추출은 `../script-extractor`, 연속 실행·AI 분석·노션 저장은 `../content-pipeline`과 연결합니다. 릴스10 실제 전체 경로 검증과 남은 운영 제약은 [시험 보고서](../content-pipeline/TEST_REPORT.md)를 따릅니다. 기존 원문·원고는 보존합니다.

## 게시 후 성과 계산 (2026-10-28)

`post_performance.py`는 제공받은 게시글 인사이트 JSON을 계산하는 로컬 도구입니다. 실제 Instagram 로그인·API 수집·정기 실행·Notion 자동 동기화는 포함하지 않습니다. 현재 Notion의 최영수 혈당과일에는 수집 항목과 데이터 대기 상태를 저장했고 실측자료는 미확보입니다.

```sh
python3 post_performance.py snapshot.json --peers cohort.json
python3 -m unittest test_post_performance test_search_two_stage
```

입력은 `post_url`, `account`, 시간대가 있는 `captured_at`, `source`(원본 위치), `scope`(`post`/`account`), `window`와 `metrics`가 필요합니다. `metrics`에는 `views`, `reach`, `likes`, `comments`, `saves`, `shares`, `profile_visits`, `follows`, `link_clicks`, `followers_at_publish`, `average_watch_seconds`, `total_watch_seconds`, `video_seconds`, `skip_rate_percent`를 선택적으로 넣습니다. 미확인은 null, 확인된 0만 0으로 기록하고 시간은 초·건너뛰기는 0~100의 원본 제공값으로 입력합니다. 별도 원자료의 단위를 확인하고 변환한 뒤 입력합니다.

등급 비교에는 `platform`, `media_type`, `distribution`(자연/유료), `views_definition`, `attribution_definition`도 필요합니다. `window`는 게시 후 같은 기간의 누적값끼리 일치시켜야 합니다. 예: `publish+7d`. 단순히 입력 라벨이 같다는 이유로 실제 측정 기간이 검증되지는 않으므로 원본 대조가 필요합니다. 계정 기간 합계는 개별 게시글 스냅샷에 넣지 말고 `scope: account`로 분리합니다.

비교군은 같은 계정·동일 비교 조건의 **다른 게시글 10개 이상**의 JSON 배열입니다. 조회수·공유·팔로우·링크유입의 중간순위 백분위를 각25% 반영한 운영 기준 `relative-v1`로 상(≥66⅔), 중(≥33⅓), 하를 계산합니다. 필수값 결측·조회수0·비교군 부족은 등급 null입니다. 업계 표준·성과 예측 모델이 아니며, 일반 공개 지표만으로는 이 등급을 계산하지 못할 수 있습니다.

노션 기록은 같은 게시물·집계기간 토글을 먼저 조회한 뒤 추가/갱신하고 기존 원고·레퍼런스를 보존합니다. 원본 API/화면의 인사이트 권한과 지원 여부는 별도 확인해야 합니다. 실제 수집·자동 저장이 검증되기 전 운영 완료로 표시하지 않습니다.
