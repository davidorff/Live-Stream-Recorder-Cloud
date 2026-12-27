V370 Source Overlay 적용 안내

대상 저장소: davidorff/Live-Stream-Recorder-Cloud
작업 브랜치: work/lsr-v370-tiktikgf-gif-transport-20261227
기준 HEAD: afe71126a366e461cc9476ce0e88c5a0c23788c2

적용 방법:
1. Live Stream Recorder를 완전히 종료합니다.
2. 기존 설치 폴더를 별도 백업합니다.
3. V370 Source Overlay ZIP 안의 Live Stream Recorder 폴더 내용을 기존 설치 폴더에 병합 복사합니다.
4. Edge 확장 프로그램의 V368 Bridge / manifest 0.55.0 파일은 변경되지 않습니다. unpacked extension을 사용하는 경우 기존 절차대로 Reload합니다.
5. AppData, 설정, Cache, 로그, 기존 녹화물, 원본 HLS Fragment와 실패 Stage를 삭제하거나 초기화하지 않습니다.

중요:
- ZIP은 기존 소스 설치 경로용 Source Overlay이며 standalone EXE 또는 설치 프로그램이 아닙니다.
- FFmpeg, FFprobe, yt-dlp 런타임 바이너리 및 사용자 데이터는 포함하지 않습니다.
- GIF를 해독한 TS 복사본과 검증 산출물은 원본 Stage 아래 별도 .lsr_tiktikgf_normalized_* 폴더에 생성됩니다. 원본 GIF 조각은 그대로 보존됩니다.
- 검증 실패 시 원본 Stage 및 GIF 파일은 삭제되지 않습니다.
- Windows Edge에서 동일한 soccerfull.net VOD를 재녹화한 실제 결과는 이 Source Overlay 적용 후 별도로 확인해야 합니다.
