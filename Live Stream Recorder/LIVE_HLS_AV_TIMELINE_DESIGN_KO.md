# LIVE HLS A/V 타임라인 무결성 설계 (V294)

작성 기준: 2026-12-14 (KST)

## 1. 목적 및 범위

저장소 `davidorff/RenameLite`의 V293 소스를 기준으로 AllSTV LIVE HLS에서 확인된 영상 반복 정지, AAC/오디오 누락, A/V offset 변동, manifest epoch 오판 및 MP4 epoch timestamp 재배치 위험을 해결한다.

- 기준 브랜치: `work/lsr-v293-tiktikpx-png-idat-vod-20261214`
- 기준 커밋: `710b122df6e7676b83bb353b0b1ad19109b41e04`
- 구현 브랜치: `work/lsr-v294-live-hls-av-integrity-20261214`
- 구현 목표 버전: V294
- 오직 LIVE HLS dedicated TS receive/inspect/remux/finalize 경로만 변경한다.
- 일반 HLS VOD, TIKTIKPX PNG-iTXt 복구, yt-dlp VOD 경로는 변경하지 않는다.

본 문서는 설계 결정 기록이며 실제 Windows 실녹화 검증 결과가 아니다.

## 2. 근거 증거 및 한계

### 2.1 사용자 제공 패킷 감사 CSV

파일: `LSR_LIVE_HLS_5103_5114_packet_audit.csv`

12개 TS 세그먼트 5103–5114가 수록되어 있다. 모든 세그먼트에 영상 패킷이 60개 존재한다. 오디오 패킷은 5105, 5108, 5111, 5114에서 0개이며 각 행의 오디오 PTS/DTS도 비어 있다. 나머지 8개 세그먼트에는 오디오 패킷이 존재한다.

5103:
- Video PTS/DTS first: 1.500 / 1.400 s
- Audio PTS first: 1.500 s
- Video PTS/DTS last: 3.400 / 3.366667 s
- Audio PTS last: 3.398667 s

5104:
- Video PTS/DTS first: 3.500 / 3.400 s
- Audio PTS first: 3.420 s
- Video PTS/DTS last: 5.400 / 5.366667 s
- Audio PTS last: 4.593333 s

5103→5104의 video DTS는 연속적이다. 5104의 manifest epoch 1→0 변화는 TS 시계 리셋의 증거가 아니다. Manifest epoch 추적/정규화 오류 가설을 우선 조사한다.

CSV의 `audio_packets`는 AAC sample 수가 아니다. 이 표만으로 AAC sample 손실량, sample-exact audio duration, 전체 A/V drift를 계산하지 않는다. 정확한 오디오 clock audit에는 원본 TS의 ADTS frame/sample count 및 각 AU PTS가 필요하다.

### 2.2 기타 사용자 증거 요약

- TS decode에서 sequence 3197–3199 및 3207–3209 각각 약 6초 구간 동안 반복 영상 프레임을 관찰했다. 반복 현상은 MP4 병합 전 TS에서도 존재했다.
- 이 반복의 최초 원인이 방송 encoder, upstream ingest, CDN, network delivery 중 무엇인지는 현재 증거만으로 확정할 수 없다.
- TS audio PID가 실제 없는 sequence: 5105, 5108, 5111, 5114.
- 진단 index가 anomaly 주변 세그먼트에도 reason을 붙인 사실을 실제 누락으로 오인하지 않는다.
- OneDrive ZIP에는 TS evidence d01 226개, d02 11개 및 manifest snapshot이 포함되었으나 전체 1,938개가 모두 있지는 않다.
- 최종 녹화 MP4는 증거 ZIP에서 확보되지 않았다. 따라서 final MP4와 원본 TS의 packet/frame 대조는 아직 수행하지 못했다.

### 2.3 CI 기준선

V293 Actions Run #34, ID `49217720248`, HEAD `710b122df6e7676b83bb353b0b1ad19109b41e04`는 실패했다. 인수인계에 기록된 실패 원인은 LIVE HLS가 아니라 `tools/test_v274_ytdlp_vod_403_manifest_refresh.py:203`의 과거 `APP_VERSION = "V291"` 고정 검사다. V294 CI 이식 시 이 상속 version assertion을 현재 버전과 일치시킨다. VOD 로직 자체는 수정하지 않는다.

## 3. 원인별 설계 결정

### 3.1 세 종류 epoch를 독립 관리

하나의 epoch 숫자를 여러 계층에서 공유하지 않는다.

1. **Playlist epoch**: HLS manifest의 segment discontinuity identity. Sequence/playlist identity에 묶인 논리 상태다.
2. **Codec epoch**: H.264 SPS/PPS, AAC configuration, PID/track layout 등 실제 elementary-stream decoder configuration identity.
3. **Remux worker epoch**: mux.js/Deno process 및 init segment가 새로 시작된 횟수.
4. **Output timeline epoch**: 최종 MP4가 하나의 연속 decode clock으로 안전하게 표현할 수 있는 timestamp domain. Playlist/codec/worker epoch와 1:1이라고 가정하지 않는다.

Worker restart만으로 source timestamp epoch가 새로 생겼다고 간주하지 않는다. HLS discontinuity만으로 codec change라고 간주하지도 않는다.

### 3.2 Manifest epoch state machine

상태: `UNANCHORED → ANCHORED → AMBIGUOUS/CONFLICT`.

- 신규 녹화 최초 playlist는 그 playlist 내부의 discontinuity sequence를 기준으로 anchor한다.
- `EXT-X-DISCONTINUITY-SEQUENCE`가 있으면 표준 절대 값을 기준으로 mapping한다. 이전에 관측한 동일 media sequence와 결과가 다르면 manifest conflict다.
- 태그가 없고 이전 sequence overlap이 있으면 모든 overlap에서 계산한 epoch offset이 동일해야 한다. 한 개만 맞고 나머지가 충돌하면 fail-closed.
- overlap이 없더라도 새 playlist의 첫 media sequence가 직전 high-water sequence + 1이면, 같은 manifest identity 안에서 직전 확정 epoch를 anchor로 삼고 새 playlist 안에 실제 표시된 discontinuity 증가분을 적용할 수 있다.
- overlap이 없고 sequence가 직전 high-water + 1보다 크면 중간에 놓친 discontinuity를 배제할 수 없으므로 `AMBIGUOUS`로 종료한다. epoch offset 0으로 재설정하지 않는다.
- 동일 sequence에 대해 확정한 epoch mapping은 immutable이다. 이전 값으로 덮어쓰거나 `max()`로 충돌을 숨기지 않는다.
- manifest identity 변경 시 기존 epoch state를 상속하지 않는다. 새 source identity로 시작한다.
- HLS RFC 8216은 discontinuity tag가 sliding window에서 제거되면 `EXT-X-DISCONTINUITY-SEQUENCE`를 증가시켜 기존 segment epoch identity를 보존하도록 요구한다. 누락/불일치 manifest를 조용히 정상화하지 않고 진단에 남긴다.

### 3.3 Codec epoch 및 안전한 전환

- Codec fingerprint 변경은 playlist epoch와 독립적으로 감지한다.
- SPS/PPS 또는 AAC decoder configuration 변경을 발견하면 exact TS payload를 보존하고 새 decoder init이 유효한 첫 VCL IDR까지 대기한다.
- 이전 remux worker에는 새 configuration payload를 보내지 않는다.
- 첫 안전 IDR 전 여러 configuration 변경이 관찰되면 임의로 선택하지 않고 incomplete 처리한다.
- codec change를 이유로 prior audio/video source clock checkpoint를 reset하지 않는다.
- timestamp reset은 새로운 codec epoch라는 이유로 허용하지 않는다.
- HLS discontinuity parser reset은 TS transport/PID continuity parser 상태만 분리할 수 있다. Source PTS/DTS comparison state는 별도이며 자동 reset하지 않는다.
- IDR 전 withheld segment 범위는 결과 report에 누락 구간으로 기록한다. 실제 media sample을 생략하면서 정상 완성으로 표시하지 않는다.

### 3.4 AAC / Video timeline audit

Audio clock:
- 실제 검증된 ADTS AAC frame 수와 sample rate로 duration을 계산한다.
- 한 AU/frame의 duration은 sample count × 90 kHz / sample rate로 표현한다.
- PTS rollover는 33-bit wrap 규칙으로 처리한다.
- AAC가 없는 segment에서는 observed audio end를 움직이지 않는다. `EXTINF`를 audio duration에 더하지 않는다.
- 다음 audio PTS와 마지막 실제 관측 audio end의 차이로 실제 gap/overlap을 계산한다.
- AAC sample/PTS가 없었던 구간은 `audio-clock-unknown`으로 남기며 추정값으로 복구하지 않는다.

Video clock:
- Packet PTS 역행 단독으로 오류 판정하지 않는다. H.264 B-frame presentation reorder가 가능하다.
- Transport/fragment decode order의 DTS continuity를 검사한다.
- Final decode에서 frame presentation timestamps와 duration을 확인한다.
- 같은 decoded picture hash가 일정 시간 지속되면서 presentation time이 계속 진행하는 현상을 별도 `repeated-frame-content` 진단으로 기록한다. 정적 장면과 encoder/source freeze를 파일만으로 완벽히 구분할 수 없으므로 원인을 단정하지 않는다.

A/V:
- Audio sample clock과 video DTS/decoded presentation clock을 독립적으로 계산한다.
- 두 clock의 관측 offset 변화량을 기록하되 고정 offset 보정, track 이동, sample drop/insert를 하지 않는다.
- Audio missing/gap 뒤 3-segment recovery grace로 offset 변화가 정상화되었다고 승인하지 않는다.
- A/V offset이 바뀌었더라도 개별 source clock이 단조롭다면 source timing을 보존하고 `source-degraded` 근거로 보고한다.
- backward reset/overlap 및 clock identity가 증명되지 않는 epoch 경계는 동일 output clock에 합치지 않는다.

### 3.5 Remux worker 진단

- `inspectFragment`의 positive forward gap은 source timeline fact로 유지한다.
- `diagnosticTimelineIssues`에 forward gap count도 포함한다. zero issue count가 positive gap을 숨기지 않도록 한다.
- 다음을 독립 count/event로 남긴다: audio-less source segment, audio forward gap, video DTS gap, decode overlap, codec/track change, fragment structure issue, repeated decoded picture.
- Positive gap은 timestamp를 이동하거나 무음을 넣지 않고 그대로 보존할 수 있으나 final status는 `source-degraded`다.
- Backward decode overlap/clock reset은 재배치로 정상화하지 않고 단일 MP4 append를 거부한다.

### 3.6 tfdt / 단일 MP4 policy

- `SingleMp4OutputWriter._epoch_offset_for_pending`는 이전 epoch 끝에 새 epoch를 맞추는 공통 tfdt offset을 계산/적용하지 않는다.
- Source tfdt는 원본 tick 값 그대로 보존한다.
- 새 epoch 시작이 직전 track decode end보다 앞서면 overlap/reset으로 분류하고 단일 MP4 연결을 거부한다.
- 새 epoch 시작이 뒤에 있으면 그 positive gap은 그대로 둔다. 이 경우 MP4는 decode 가능할 수 있으나 source-degraded다.
- Playlist/codec/worker epoch change만 있고 track mapping, timescale, sample description, clock continuity가 증명되면 tfdt 변경 없이 동일 MP4에 연결 가능하다.
- Clock reset 또는 mapping 불명확이면 독립 output epoch 파일 기능이 별도로 구현·검증되기 전까지 incomplete로 끝내고 TS evidence를 보존한다. 현재 구현 단계에서는 자동 별도 MP4 생성보다 fail-closed를 우선한다.
- `_rewrite_tfdt`는 offset 0인 경우 원래 tfdt bytes를 그대로 보존해야 한다. non-zero offset 입력은 예외로 거부한다.

### 3.7 Fresh TCP connection / concurrency

- `Connection: close`, `Cache-Control`, `Pragma`만으로 새 TCP 연결이 보장된다고 간주하지 않는다.
- `force_fresh_connection=True` 요청에는 기존 recording PoolManager와 독립된 1회성 PoolManager/host pool을 사용한다. 새 manager에는 기존 TLS CA 설정과 계측 connection pool class를 그대로 적용한다.
- 1회성 manager는 응답 body 소비/응답 close 이후 항상 clear한다. 예외/redirect/stop 경로에서도 cleanup을 보장한다.
- 기존 persistent manager의 healthy host pool은 닫지 않는다. 같은 host의 동시 정상 요청도 영향을 받지 않아야 한다.
- `new_tcp_connection=True` 및 `connection_reused=False` 계측이 실제 요청에서 확인되지 않으면 fresh connection 성공 로그를 남기지 않는다.
- Cookie/Authorization/Origin redirect 제한과 TLS verify-required 정책을 유지한다.

### 3.8 Final verification / terminal status

최종 결과는 별도 dimension으로 기록한다.

1. `container_structure`: ftyp/moov/moof/mdat, track map, sample descriptions, data extents.
2. `decode_integrity`: FFprobe stream/packet/frame scan 및 FFmpeg 전체 A/V decode with error-exit.
3. `timeline_integrity`: DTS monotonicity, audio sample clock gaps/overlap, presentation timing, A/V offset trend, cross-epoch continuity.
4. `source_quality`: 원본 audio absence/gap, repeated-frame evidence, source-side discontinuity.
5. `evidence_integrity`: per-sequence TS SHA-256, input/output counts, retained evidence inventory.

Terminal status:
- `complete`: 모든 필수 구조/전체 decode/clock checks 통과, sequence/evidence 완전, 원본 media degradation 없음.
- `source-degraded`: 컨테이너/전체 decode는 유효하지만 실제 source에 오디오 결손, forward gap, 반복 프레임 이상 등 원본 품질 문제가 확인됨. 파일은 playable output으로 보존 가능하나 정상 녹화 완료로 표시하지 않는다.
- `incomplete`: 누락 sequence, decode error, clock reset/overlap, unknown epoch, incomplete evidence, 또는 필수 final verification 미실행/실패. 정상 완료 파일로 승격하지 않는다.
- Structure-only 검사만으로 `complete` 또는 `source-degraded` 승격 금지.
- 사용자 파일 덮어쓰기 금지. 검증 전 RAW TS, diagnostics, SHA-256, manifests, temp session을 보존한다.

## 4. 구현 순서 (V294)

1. V293 기준에서 구현 branch를 격리한다.
2. Manifest epoch mapping ambiguity/fail-closed와 immutable overlap validation을 구현한다.
3. AAC clock state에서 EXTINF 기반 duration 합산과 A/V recovery grace를 제거한다.
4. Codec transition이 source timeline baseline을 reset하지 못하도록 변경하고, reset/overlap 시 동일 MP4 자동 worker rotate+clock reset을 제거한다.
5. Worker forward gap counters 및 source quality counters를 추가한다.
6. Single MP4 writer non-zero tfdt rebase를 거부하고 원본 tfdt 보존을 강제한다.
7. Fresh request 전용 isolated PoolManager와 thread-safe cleanup/metrics를 구현한다.
8. Final full decode + timeline verifier 및 complete/source-degraded/incomplete reporting을 LIVE HLS finalize path에 연결한다.
9. VOD/TIKTIKPX regression, HLS engine tests, new LIVE-specific fixtures, Node worker regression 및 Ubuntu cloud validation을 실행한다.

## 5. 회귀 테스트 행렬

### Playlist state
- 초기 manifest, explicit DSQ, DSQ absent.
- window overlap 1개/다수, consistent offsets, inconsistent offsets.
- no-overlap exact next sequence, no-overlap skipped media sequence.
- DSQ decrease, same-sequence epoch mutation, removed discontinuity tag.
- manifest identity/host/path switch, stale playlist replay, concurrent watcher update.

### Codec / output transition
- no codec change.
- SPS/PPS resolution/profile change with same-segment IDR.
- changed SPS/PPS followed by non-IDR segments then IDR.
- multiple codec changes before safe IDR.
- audio ADTS config change.
- explicit HLS discontinuity with continuous source clock.
- codec change without HLS discontinuity.
- HLS discontinuity plus source timestamp reset.
- writer cross-epoch tfdt source start: exact continuation, positive gap, one-tick overlap, large overlap/reset, timescale mismatch.

### A/V source timeline
- AAC absent for one and multiple consecutive segments.
- AAC present but shorter than EXTINF.
- AAC PTS/sample-clock gap and overlap.
- AAC PTS 33-bit wrap.
- sample rate/channel configuration change.
- monotonic video DTS with reordered PTS (must pass).
- video DTS reset/overlap (must fail).
- A/V offset stable, one-time step, gradual drift, offset shift after audio gap.
- repeated decoded picture with advancing frame PTS; distinguish diagnostic from decode failure.

### Worker / finalization
- worker forward gap contributes to diagnostic counter.
- audio-less segment emitted as video-only without synthetic AAC.
- no hidden/zero timeline counter while positive gaps exist.
- full decode success, malformed fragment, corrupted audio packet, missing track, empty track, unknown timeline.
- source-degraded output playable but never terminal `complete`.
- verifier unavailable/fails => incomplete and temp evidence retained.
- user destination collision => unique destination, never overwrite.

### HTTP connection
- normal request may reuse persistent connection.
- every force-fresh call must report new TCP connection and no reuse.
- repeated fresh requests each use independent connection.
- concurrent normal requests on same host.
- concurrent fresh and normal requests on same host.
- other-host pool remains open.
- same-host and cross-host redirect, 3xx response cleanup, HTTP error cleanup, body-read exception, stop cancellation, TLS failure.
- ensure ephemeral pool cleanup on every exit path.

### Scope regression
- run all existing `hls_engine/tests` and existing HLS-related app/tool tests.
- run all VOD/TIKTIKPX/PNG-iTXt/YTDLP 403 tests unchanged except inherited APP_VERSION assertion maintenance.
- V293 Source-only packaging allowlist/forbidden content checks retained.
- No LIVE HLS FFmpeg capture fallback, no re-encoding, no AAC/frame synthesis.

## 6. Acceptance criteria before release

- No live HLS source timestamp / tfdt adjustment code remains in the successful output path.
- 5105/5108/5111/5114 behavior is reported as missing source audio, never as reconstructed audio.
- No EXTINF substitution for AAC sample duration.
- No grace-window offset recovery acceptance.
- Playlist epoch cannot silently return to zero after window movement.
- Codec change does not reset audio/video clock baseline.
- Positive worker forward gaps are visible in aggregate final diagnostics.
- Fresh request metric proves a new TCP connection.
- Full A/V decode and timeline check are required for final normal completion.
- No source evidence/temp cleanup before final verification and SHA-256 checks.
- All cloud tests pass.
- Real Windows AllSTV LIVE capture and player playback are still required before declaring production success.

## 7. Current non-claims

This document does not state that the missing audio can be restored, that the repeated picture cause has been attributed to the broadcaster/CDN, that the final MP4 has been compared to the full TS source, or that Windows runtime playback has been validated.
