V369 Source Overlay 적용 안내

대상 저장소: davidorff/Live-Stream-Recorder-Cloud
작업 브랜치: work/lsr-v369-complete-hls-fragment-stage-recovery-20261227
기준 HEAD: 99ac1790d7843e67012d5192c1a2461fe98906d2

적용 방법:
1. Live Stream Recorder를 완전히 종료합니다.
2. 기존 설치 폴더를 별도 백업합니다.
3. V369 Source Overlay ZIP 안의 Live Stream Recorder 폴더 내용을 기존 설치 폴더에 병합 복사합니다.
4. Edge 확장 프로그램에는 기존 V368 Bridge / manifest 0.55.0 파일이 그대로 포함됩니다. 확장 프로그램 파일은 바뀌지 않았지만, 기존 unpacked extension을 사용하는 경우 기존 절차대로 Reload합니다.
5. AppData, 설정, Cache, 로그, 기존 녹화물, 임시 HLS Fragment와 실패 복구 자료는 삭제하거나 초기화하지 않습니다.

중요:
- ZIP은 기존 소스 설치 경로용 Source Overlay이며 standalone EXE 또는 설치 프로그램이 아닙니다.
- FFmpeg, FFprobe, yt-dlp 런타임 바이너리 및 사용자 데이터는 포함하지 않습니다.
- Windows 실기기에서 V369 버전과 Edge Bridge V368 / 0.55.0을 확인한 후 동일 soccerfull.net VOD를 재시험해야 합니다.
- 이전 실패 Stage(D:\Cache\.lsr_ytdlp_xu3p694c)가 남아 있다면 삭제하지 마십시오. V369의 자동 경로는 새 녹화 작업의 stage에 적용됩니다. 보존된 이전 Stage는 원본으로 남겨두십시오.
