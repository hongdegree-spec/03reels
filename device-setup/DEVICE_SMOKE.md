# 두 실기기 검증 준비와 현재 차단

현재 초안은 무해한 테스트 준비/모의 검증까지다. 운영 Mac의 device_dispatch 설정은 없고,
승인된 PC worker 연결·서로 일치하는 소스/기기 증명·submit/lookup/stop/결과 반환 어댑터도
확인하지 못했다. 과거 PC 전용 준비 파일·Tailscale 설치/호스트 이름만으로 승인된 실행
연결이 있다고 간주하지 않는다. 새 포트·터널·OAuth scope·비용·서비스를 만들지 않았다.
따라서 실기기 두 대 실행·Slack/Pixel 외부 반환은 **미실행**, 운영 전환도 **차단**이다.

## 어댑터 계약 (기존 승인 연결의 host bootstrap만 주입)

`ide_bridge.tick(..., device_adapter=adapter)`에 인증 완료 객체를 주입한다. 현재 CLI는
임의 모듈/쉘/경로를 설정이나 사용자 메시지에서 불러오지 않는다. 이 연결 bootstrap은
현 환경에 없으므로 별도 연결 검증/통합이 남는다. `dynamic-dispatch.example.json`은
기본 disabled이며 실제 기기/계정/파일/고객 권한을 임의로 채우지 않는다.

- `heartbeat(device) → {identity, info}`: 기존 승인 identity, 같은 source_revision,
  기기 재시작 뒤에도 영속 증가 sequence, 실제 collected_at(동기화된 시각), ready,
  capabilities/accounts/files/customer_scopes(논리 ID), screen_state, screen_active, background_active,
  background_weight, active_jobs/active_weight, active_operations(이 원장 operation ID),
  queued_weight, load_ratio=1분load/논리코어, ram_ratio, disk_free_gib,
  background_slots/background_weight_limit. 무응답/오래된/미래/지연 probe는 갱신하지 않는다.
- `submit(device, operation, token, job)`는 승인 연결에서 한 번만 호출한다. device/source,
  작업권·스레드·지시/리비전·범위·기능/계정/파일을 검증하고 로컬 `WorkerJournal`의
  영속 시작·슬롯 fencing을 거친 기존 실행기에 인계한다. 로컬 preflight는 같은 화면
  점유/사용자 우선/디스크/load를 다시 확인한다. 로컬 창 강제 닫기나 포커스 강탈은 금지한다.
  화면 lease가 있는 executor만 화면을 사용한다. 백그라운드 프로필의 executor는 화면을
  사용하지 않아야 하며, 화면 필요 시 같은 작업의 정상 중단/체크포인트 확인 후 별도 화면
  단계가 필요하다. 이를 실제 executor에서 검증하기 전 profile.screen=false를 허용하지 않는다.
- `lookup(device, operation)`은 기존 작업만 조회한다. ACK/결과는
  `{identity, operation, acknowledged:true, result?}`. 결과 문자열 4필드는 기존 계약을 따른다.
  ACK/실행이 확인되거나 응답이 유실되면 다른 기기/새 operation으로 재제출하지 않는다.
- `stop(device, stop_operation, target_operation)`/`lookup_stop`은 정상 중단 후
  `{identity, operation:stop_operation, stopped:true}`를 반환한다. 종료 미확인 예약은 보존한다.
- 결과는 host의 `ReturnAdapter`가 원 Slack durable outbox/Pixel receipt에 보낸다.
  고객 파일 첨부/Cloud 렌더 검수/미디어 반환은 기존 전용 파이프라인의 책임이며 이 텍스트
  결과 계약으로 MP4 검수/전송 성공을 대신하지 않는다. PR #3은 이 브랜치에 합치지 않았다.
- 기존 Pixel UI의 `pixel_office.enqueue` 메타데이터 계약을 읽을 수 있다. main에는 Pixel
  HTTP/UI 소스가 없으므로 다른 Mac 변경을 복사하지 않고 `device_ingress.enqueue_pixel`을
  인증 완료 caller용 내부 함수로 제공했다. 운영 HTTP/UI 인증 연결 자체는 별도 검증이다.

## 비고객 실기기 샘플 순서 (현재 실행하지 않음)

1. 두 기기의 같은 깨끗한 소스·기존 승인 identity/계정/논리 파일·화면 상태/사용자 우선·
   기존 작업권 inventory를 읽는다. 현재 Mac 저장창·별도 검증·paused 작업에는 손대지 않는다.
2. 운영 watermark/DB를 복사하지 않은 별도 테스트 상태와 명시 승인된 개발 테스트 반환처를
   사용한다. 꽃나음·기존 Slack 지시/과거 시험 스레드를 샘플로 사용하지 않는다.
3. 새 비고객 개발 테스트 2건을 PC로/맥북으로 명시해 각 기기에서 작은 임시 텍스트 생성과
   해시 읽기만 수행한다. 삭제·고객 자료/Notion·영상 렌더·서비스 설치는 범위에 없다.
4. 동일 스레드 후속과 Pixel 테스트 한 건을 같은 receipt로 재접수하여 원래 반환처를 확인한다.
5. 실제 전송 응답을 테스트 어댑터에서 한 번 누락한 뒤 같은 operation lookup으로만 복구한다.
   기기 네트워크를 강제로 끊거나 사용자의 앱/프로세스를 종료하지 않는다.
6. 원 접수·작업권·기기 로컬 시작·ACK·결과/반환 영수증·중복 실행 0·원 thread/receipt를
   대조한다. 양쪽 실물 E2E와 운영자 검토 전 migration_verified를 켜지 않는다.

모의 실행(실기기 성공 아님):

```sh
cd auto-dev-agent
python3 -B -m unittest test_device_dispatch test_direct_slack test_pc_dispatch test_pc_route -q
```

롤백·판단 초기값은 [한국어 기획](DYNAMIC_ASSIGNMENT.md)에 있다.
