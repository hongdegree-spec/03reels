# 음성 보정 정규 가이드 (릴스·숏폼 음성 복원·음량)

> 2026-12-14 사용자 확정: "음성 보정이 필요할 경우에는 그 시스템으로 진행하고, 소음이 많은 경우에는 기존처럼, 소음이 별로 없는 경우에는 살짝 약하게, 음량은 기존보다 살짝 더 크게."
> 근거 실측: 2026-12-12 꽃나음 04 `최종V3` 오미자 원음 재보정(§8), 같은 편 v13·v14·v16 구간 원인 규명.
> 이 문서는 `영상편집기능/editor/README.txt`보다 우선한다. 컷 간격·발화 보호는 `CUT_EDITING_GUIDE.md`를 함께 따른다.

---

## 1. 표준 라이브러리 (고정)

| 역할 | 표준 | 고정 조건 |
| :--- | :--- | :--- |
| 잡음 제거 | **DeepFilterNet3** | 48kHz, checkpoint epoch120, `post_filter=False`, `pad=True`(지연 보상). 모델 가중치는 캐시 재사용, 새 소스마다 추론 1회 |
| 발화 보호 | **Silero VAD** v6 | 비음성 구간 감쇠만. **시간축에서 샘플 삭제 0** |
| 포스트·측정 | **FFmpeg** | highpass / acompressor / alimiter / atempo / ebur128 / silencedetect |
| 발음 압축(필요 시) | FFmpeg `atempo` 또는 **rubberband** | 음높이 고정. 컷편집은 `faster-whisper` 단어 타임스탬프 + rubberband (`CUT_EDITING_GUIDE.md`) |

`auto-editor`, `afftdn` 같은 대체 경로를 표준으로 쓰지 않는다. 비교·임시 확인에만 쓴다.

## 2. 처리 순서

1. 소스 PCM 추출 (48kHz) → 2. **강도 분기 판정**(§3) → 3. DeepFilterNet3 추론 1회 → 4. Silero VAD 발화 보호 → 5. FFmpeg 포스트(하이패스·컴프·리미터) → 6. 발음 압축이 필요한 구간만 atempo/rubberband → 7. **음량 정렬**(§5, 마지막 1회) → 8. 측정 검수(§7)

## 3. 강도 분기 — 소음이 많은 경우 / 적은 경우

녹음 상태를 먼저 측정해 한쪽으로 정한다. 두 모드를 겹쳐 쓰거나, 애매할 때 풀 강도부터 걸지 않는다.

| 판정 항목 | 소음 많음 → **풀 강도** | 소음 적음 → **약한 강도** |
| :--- | :--- | :--- |
| 배경 바닥 `p10` (20ms 프레임 RMS) | `-48 dBFS` 초과 (실측 문제 구간 `-38.1 dBFS`) | `-50 dBFS` 이하 (실측 정상 구간 `-55 ~ -57 dBFS`) |
| 대사 사이 잡음 | 들림 (지속 잡음·리버브·바람·에어컨) | 들리지 않음 |
| 6~16kHz 대역 | 손실 없음/잡음 지배 | 원음 대역 보존됨 |

`-48 ~ -50 dBFS` 사이처럼 애매하면 **약한 강도로 먼저** 처리하고, 6~16kHz에 잔여 잡음이 남을 때만 풀 강도로 올린다(최소 조치 우선).

### 3-1. 풀 강도 (기존 방식 고정값)

- DeepFilterNet3: `atten_lim_db=None`(제한 없음), `post_filter=False`, `pad=True`
- Silero VAD: threshold `0.35`, 최소 발화 `80ms`, 최소 침묵 `100ms`, 발화 앞 `100ms`·뒤 `150ms` 보호, attack `40ms` / release `150ms`, **샘플 삭제 0**
- FFmpeg: `highpass=f=80` + `acompressor=threshold=0.0630957:ratio=1.8:attack=15:release=180:knee=2.828427` + `alimiter=limit=0.84:attack=5:release=100:level=0:latency=1`
- 잔여 말 사이 잡음(선택): 5ms RMS 기준 log-gain downward expansion, threshold `-20 dBFS` / ratio `6` / 최대 감쇠 `36 dB`, 양방향 `sigma 7.5ms` 램프. 2.5kHz 이상 에너지 비율 35% 초과 자음 프레임은 감쇠 `6 dB` 이내 보호

### 3-2. 약한 강도 (2026-12-14 신규)

이미 조용한 녹음에 풀 강도를 걸면 고역(`6k~16kHz`)이 깎이고 게이트 플러터가 생긴다. 그 손실을 막는 것이 목적이다.

- DeepFilterNet3: **`atten_lim_db=8`** (허용 범위 `6~10 dB`), `post_filter=False`, `pad=True`
  - 감쇠 상한이 없으면(`None`) 모델이 조용한 구간까지 눌러 20~40ms 단위로 게이트가 급격히 열고 닫힌다. 상한을 걸면 그 개폐 폭이 줄어 고역이 남는다.
- **dry/wet 믹싱**: wet(DFN3 출력) `0.8` + dry(원음) `0.2`, 길이·정렬 동일, 합산 시 정규화 없음

  ```
  ffmpeg -i dry.wav -i wet.wav -filter_complex \
    "[0:a]volume=0.2[d];[1:a]volume=0.8[w];[d][w]amix=inputs=2:normalize=0:dropout_transition=0[m]" \
    -map "[m]" mixed.wav
  ```

  원음 20%가 남아 고역 과도와 어미 꼬리가 보존되고, DFN3가 지운 대역의 위상이 되살아난다.
- Silero VAD: **최소 감쇠만**. 비음성 구간 최대 감쇠 `8 dB`, attack `60ms` / release `300ms` 램프, 하드 뮤트·샘플 삭제 0
- FFmpeg: `highpass=f=60` (풀 80Hz보다 낮게), 컴프는 `ratio 1.3` 이하 또는 미적용, `alimiter`는 풀 강도와 동일
- 시작값 `8 dB`·wet `0.8`은 §7 검수에서 `6~10 dB` 범위 안에서 조정한다(6dB 이하는 잔여 잡음이 남고, 10dB를 넘기면 고역이 다시 깎인다).

## 4. 두 모드 공통 금지 사항

- 같은 소스에 DeepFilterNet3 재추론 금지 — 캐시된 결과를 쓴다(소스 SHA-256 + 모델 snapshot 키).
- 게이트 하드 뮤트, 비발화 구간 삭제, 구간별 임의 게인 금지.
- 다른 대사 소스로 기존 처리 음성·DFN 캐시를 재사용 금지. 새 대사는 새로 추출·추론한다.
- 음량은 마지막에 한 번만 맞춘다. 중간 단계에서 올렸다가 내리면 리미터·컴프 동작이 달라진다.

## 5. 목표 음량 — `-13.0 LUFS`

| 항목 | 기준 | 허용 |
| :--- | :--- | :--- |
| 통합 음량(Integrated) | **`-13.0 LUFS`** | `-13.5 ~ -13.0 LUFS` |
| True Peak | `-1.5 dBTP` 목표 | **`-1.0 dBTP` 이하** |
| 클리핑 샘플 | 0건 | 0건 |
| 시작 무음 | `0.10초` 이하 | `0.10초` 이하 |

- 기존 `-14.0 LUFS`보다 약 `+1.0 dB` 크다. 게인은 전체 1회 고정 오프셋으로만 준다.
- 측정은 **최종 AAC 인코딩을 디코딩한 뒤** 한다(PCM 측정값과 0.05~0.1dB 차이가 난다).
- 부분 교체 시에는 본편 정상 구간과의 차이를 재서 그 오프셋만 새 음성에 적용한다(2026-12-12 사례: `-0.600 dB`).

측정·확인 명령:

```
ffmpeg -hide_banner -nostats -i out.mp4 -af ebur128=peak=true -f null -            # I: / Peak: 요약 확인
ffmpeg -hide_banner -nostats -i out.mp4 -af silencedetect=n=-40dB:d=0.12 -f null - # 시작 무음·내부 무음
ffmpeg -v error -i out.mp4 -map 0:a:0 -f f32le -acodec pcm_f32le - | python3 -c \
  "import sys,array;a=array.array('f');a.frombytes(sys.stdin.buffer.read());print('peak=%.6f clipped=%d'%(max(abs(x) for x in a),sum(1 for x in a if abs(x)>=0.9999)))"
```

FFmpeg 필터로 한 번에 맞출 때는 `loudnorm=I=-13.0:TP=-1.5:LRA=11`을 쓸 수 있다(1패스로 `-13.0 LUFS` 확인). 다만 loudnorm은 자체 게이트·리미터로 다이내믹을 바꾸므로, 이미 믹스된 본편에는 고정 게인 + `alimiter`를 우선하고 loudnorm은 전체 신규 음성에만 쓴다.

## 6. 부분 교체·패치 규칙

1. 촬영본 원본 파일에서 **소스 타임코드로** 해당 대사만 PCM 추출(재인코딩된 본편에서 뽑지 않는다).
2. 새 추출분에 §3 파이프라인 1회 적용 — 이전 처리본과 섞지 않는다.
3. 본편에 넣을 때 **25ms 고정 시계 크로스페이드**, 경계 클릭·레벨 점프 0 확인.
4. 압축 비율·샘플 시계는 기존 타임라인 값을 유지한다(atempo는 음높이 유지 WSOLA, 앞뒤 300ms 분석 여유).
5. 교체 밖 구간은 파형 상관 `0.999` 이상 유지(고정 게인만 다름). 영상 컷 이동 0프레임, 입모양 1프레임(33.3ms) 이내.

## 7. 검수 체크리스트 (수치로 확인)

- [ ] 통합 음량 `-13.5 ~ -13.0 LUFS`, True Peak `-1.0 dBTP` 이하, 클리핑 0
- [ ] 배경 바닥 `p10 ≤ -50 dBFS` (정상 구간 대비 3dB 이상 들뜬 구간 0)
- [ ] `6k~16kHz` 대역이 정상 구간 대비 **5dB 이내** (10dB 이상 깎이면 먹먹 — 약한 강도로 되돌아간다)
- [ ] 게이트 플러터 0: 20~40ms 단위 급격한 개폐 없음
- [ ] 어미(`-요`, `-세요`, `-는데`) 꼬리 잘림 0, 첫 자음 먹힘 0
- [ ] 길이 변화 0, 시작 무음 `0.10초` 이하
- [ ] `python3 영상편집기능/editor/guide_check.py <mp4> --sfx-cues cues.json` 통과(`integrated_lufs`·`true_peak_db` 확인)

## 8. 실측 근거 (2026-12-12 꽃나음 04)

| 구간 | 처리 | 배경 바닥 p10 | 6~16kHz |
| :--- | :--- | ---: | ---: |
| 정상 비교 `20~24초` | 풀 강도(본편) | `-46.1 dBFS` | `-8.9 dB` |
| `26.5~28.7초` 수정 전 | 원본 재처리 | `-38.9 dBFS` (표 기준 정상 대비 +7dB) | `-13.5 dB` |
| `26.5~28.7초` 수정 후 | 본편 캐시 + 구간 EQ/컴프 | `-57.1 dBFS` | `-13.6 dB` |
| `28.7~30.3초` 수정 전 | 원본 복구 | `-49.0 dBFS` | `-24.2 dB` (10dB+ 손실, 먹먹) |
| `28.7~30.3초` 수정 후 | 5.5kHz 셸프 +8dB·컴프 | `-59.9 dBFS` | `-16.5 dB` (7.7dB 복원) |

같은 편 v13에서 확인된 결함: ① 클리핑 없음(최대 `-1.3 dBFS`) ② `드세요↔산미가` 사이 잔여 노이즈 `-37~-44 dB`가 `-14 LUFS` 증폭으로 지직거림 ③ `26.69~26.85초` DFN3 게이트 20~40ms 플러터 ④ `진짜` 1.6배 압축 구간 rubberband 그레인.
→ ②③④가 "소음이 적은데 풀 강도를 건" 결과다. 약한 강도(§3-2)와 압축 강도 하향이 이 결함의 대응이다.

## 9. 코드·검사 연결

- `editor/guide_check.py`: `LUFS_RANGE=(-13.5,-13.0)`, `TRUE_PEAK_MAX=-1.0`. 무음 `-32dB/0.12초`는 "발음 보호 구간인지 확인" 신호로만 쓴다(컷 판정 기준은 `CUT_EDITING_GUIDE.md`의 `-38~-42dB`).
- `editor/edit-guide.mjs`: `automaticCheck` 결과가 같은 범위를 벗어나면 `LOUDNESS`·`TRUE_PEAK` 하드 실패로 렌더 승인을 막는다.
- 이 저장소에는 DeepFilterNet3·Silero VAD 실행 코드가 없다. 실제 처리와 파라미터 적용은 위 표준값으로 하고, 산출 MP4는 `guide_check.py`로 검사한다.
