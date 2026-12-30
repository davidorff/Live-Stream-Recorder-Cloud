V372 Evidence-Gated HLS Manifest Gap Recovery

기준: V371, commit 905c3fa0286f3b9d496d2acbbf66dcaba785dbf3

설치:
기존 V371 설치 폴더에 이 ZIP의 "Live Stream Recorder" 폴더 내용을 병합 적용합니다. 단독 EXE/설치 프로그램이 아닙니다. 기존 사용자 설정, AppData, Cache, 녹화 파일은 건드리지 마십시오.

복구 동작:
- 정확한 unanchored manifest epoch-map 오류에만 최대 12회의 제한적 fresh-manifest 확인을 수행합니다.
- 이전에 검증한 미디어 Manifest와 현재 Manifest의 scheme/host/port/path가 같아야 하며 LIVE playlist여야 합니다.
- 최대 8개 누락 Sequence 범위에서 현재 Manifest가 광고하는 TS 후보를 가까운 순서로 확인합니다.
- TS에 muxed H.264/AAC, SPS/PPS, 첫 VCL IDR, 오디오 샘플 및 Audio/Video PTS/DTS가 확인되어야 합니다.
- 누락 구간은 진단 로그에 명시적으로 기록합니다.
- 기존 SingleFmp4OutputWriter가 새 Worker의 실제 source clock을 이전 epoch 끝과 비교합니다. timestamp 역행/중첩은 거부하고 forward gap은 보존합니다.
- 조건을 만족하지 못하면 기존 RAM 데이터를 삭제하지 않고 부분 녹화로 마무리합니다.

중요:
이 버전은 historical-only URI를 현재 Manifest가 광고하지 않는 경우 직접 요청하지 않습니다. stale URI는 원본 서버에서 더 이상 제공되지 않을 수 있으므로, 해당 URI의 과거 기록만으로 복구를 허용하지 않습니다.
