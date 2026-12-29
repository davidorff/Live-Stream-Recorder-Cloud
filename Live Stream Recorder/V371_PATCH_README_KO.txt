V371 Source Overlay 적용 안내

저장소: davidorff/Live-Stream-Recorder-Cloud
브랜치: work/lsr-v371-diagnostic-log-diet-20261229
기준 커밋: aa73c9e93df0c7112fdf24555daf78cf5f6bb933 (V370)
검증 방식: GitHub-hosted Actions / Draft Release

적용:
1. Live Stream Recorder를 완전히 종료합니다.
2. 기존 설치 폴더를 별도 백업합니다.
3. Draft Release의 V371 Source Overlay ZIP 안의 Live Stream Recorder 폴더를 기존 설치 폴더에 병합 복사합니다.
4. Edge 확장 프로그램 파일은 이번 버전에서 변경하지 않았습니다. 기존 설치 상태를 유지합니다.
5. AppData, 설정, Cache, 로그, 녹화물, 원본 Fragment 및 실패 Stage를 삭제하거나 초기화하지 않습니다.

중요:
- Source Overlay이며 standalone EXE/설치 프로그램이 아닙니다.
- FFmpeg, FFprobe, yt-dlp 런타임 바이너리 및 사용자 데이터는 포함하지 않습니다.
- 로그 집계는 app.py의 최종 로그 파일 기록 경계에만 적용됩니다.
- 집계 대상 이벤트의 처리/캐시/상태 갱신은 기존과 동일하게 모든 요청에 실행됩니다.
- 실행 중인 분의 요약은 다음 분 이벤트 또는 종료 flush 시점에 파일에 기록됩니다.
- Source Overlay 적용 후 실제 장시간 로그 용량과 실녹화 안정성을 별도로 확인해야 합니다.
