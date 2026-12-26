# Live Stream Recorder V367 source overlay

이 패키지는 V366을 기준으로 WebRTC MAIN-world 주입 연결과 진단 로그 용량 절감만 추가하는 소스 오버레이입니다.

## 적용 범위
- V367 app.py
- Edge Bridge manifest 0.54.0 및 WebRTC page/isolated bridge
- 진단 로그 전용 정책 모듈과 계약 테스트

## 적용 원칙
- 기존 프로그램 폴더에 백업 후 파일을 덮어씁니다.
- tools/ffmpeg.exe, yt-dlp, Deno, AppData, 브라우저 프로필, 녹화 파일은 패키지에 포함되지 않으며 수정되지 않습니다.
- 기존 녹화/복구 경로는 변경하지 않습니다.
- CDP debugger와 MSE 원본 페이로드 캡처는 사용하지 않습니다.

## 검증 범위
GitHub-hosted 회귀 검증은 소스·계약·구문 테스트입니다. Edge 브라우저에서의 실제 WebRTC 감지 및 녹화는 사용자 PC에서 확인해야 합니다.
