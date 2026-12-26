V366 소스 오버레이 적용 안내

저장소: davidorff/RenameLite
브랜치: work/lsr-v366-evidence-ttl-youtube-backoff-20261226
기준 커밋: 8c8ec5ad32e996079b0cf5b280c816e6e761a7be

ZIP 내부 파일은 Live Stream Recorder 폴더 기준 상대 경로로 구성됩니다.
기존 V365 소스 트리에 app.py와 hls_runtime_policy_v366.py를 적용하고,
hls_engine/single_mp4.py는 V365 FMP4 overlap log diet의 누적 변경본입니다.

중요:
- 본 파일은 소스 오버레이이며 독립 실행 EXE가 아닙니다.
- 실행 중인 프로그램 폴더에 소스만 교체한다고 이미 패키징된 EXE의 코드가 바뀌지는 않습니다.
- 기존 사용자 데이터, hls_source_evidence 및 녹화 파일은 이 패치 적용 과정에서 삭제하지 않습니다.
- 앱이 실행되면 hls_source_evidence 시작 정리가 수행되고, 24시간 간격의 주기 정리도 시작됩니다.
- 현재 실행 세션 폴더의 증거는 TTL을 넘겨도 앱 실행 중에는 삭제되지 않습니다.
- YouTube 실패 상태는 AppData의 `youtube_probe_backoff.json`에 영상 ID별로 별도 저장됩니다. 앱 종료 시 기존 감지 목록이 비워져도 이 sidecar는 유지됩니다. URL·쿠키·인증 정보는 저장하지 않습니다.
- 수동 재확인은 목록에서 YouTube 항목을 우클릭한 다음 'YouTube 정보 다시 확인'을 선택합니다.

Cloud 검증은 GitHub-hosted ubuntu-24.04만 사용하도록 구성합니다.
유료 runner는 사용하지 않습니다.
