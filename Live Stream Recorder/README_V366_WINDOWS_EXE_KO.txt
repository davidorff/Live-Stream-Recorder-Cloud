Live Stream Recorder V366 - Windows x64 EXE 오버레이
=====================================================

빌드 형태
---------
- LiveStreamRecorder.exe: Windows x64 단일 실행 파일
- CPython 3.12 x64와 Tk/Tcl 및 앱의 Python 모듈/리소스를 EXE에 포함합니다.
- PC에 Python을 별도로 설치하지 않아도 앱의 Python 코드 실행이 가능합니다.
- 별도 설치 프로그램이 아닌 기존 V366 설치 폴더용 EXE 오버레이입니다.

기존 설치본에 적용
------------------
1. Live Stream Recorder와 Edge를 완전히 종료합니다.
2. 이 ZIP을 임시 폴더에 압축 해제합니다.
3. ZIP 내부의 파일을 기존 Live Stream Recorder 설치 폴더에 덮어씁니다.
4. 기존 tools 폴더와 그 안의 실행 파일은 삭제하거나 교체하지 마세요.
5. 기존 AppData, recorder_state.json, hls_source_evidence, 녹화 파일, 임시 복구 자료를 보존합니다.
6. run.bat으로 실행합니다. 같은 폴더에 LiveStreamRecorder.exe가 있으면 EXE가 우선 실행됩니다.

필수 외부 도구
--------------
- tools\ffmpeg.exe는 앱 시작 시 필수입니다. 이 EXE 오버레이에는 포함하지 않습니다.
- 기존 tools\ffmpeg.exe 및 tools 폴더의 나머지 도구를 그대로 보존해야 합니다.
- yt-dlp, YouTube 전용 yt-dlp-nightly, Deno 등의 현재 도구도 기존 버전을 보존합니다. 앱의 기존 공식 도구 업데이트 절차만 사용합니다.
- 이 패키지만 빈 폴더에 풀어서는 완전한 신규 설치가 되지 않습니다.

Edge / Native Messaging
-----------------------
- edge_extension 폴더와 기존 manifest V365 / 0.53.0이 포함됩니다.
- run_hidden.vbs는 LiveStreamRecorder.exe가 있으면 먼저 실행합니다.
- 기존 RAM Native Host는 run_hidden.vbs를 통해 앱을 시작하므로 같은 설치 폴더에서 EXE 실행으로 전환됩니다.
- Install_RAM_NativeHost.ps1과 RAMNativeHost.cs는 기존 설치/복구용으로 포함합니다. 이미 정상 등록된 Native Host를 불필요하게 제거하지 마세요.

롤백
----
- EXE 실행을 중단하려면 LiveStreamRecorder.exe를 다른 이름으로 변경하거나 임시로 이동합니다.
- run_hidden.vbs와 run.bat의 기존 CPython 탐색 경로는 그대로 남아 있어 EXE가 없으면 기존 app.py 실행 방식으로 돌아갑니다.

보존 정책
--------
- V362 MSE 원본 페이로드 캡처 비활성화를 유지합니다.
- CDP chrome.debugger 권한과 호출을 추가하지 않습니다.
- V360 MSE 메타데이터 기반 복구 및 기존 HLS/Worker 녹화 기능을 보존합니다.
- 기존 사용자 설정, AppData, 증거 파일, 녹화 파일을 삭제하거나 초기화하지 않습니다.

검증 범위
---------
- GitHub-hosted windows-2025에서 EXE 빌드, x64 PE 확인, 리소스 smoke test 및 ZIP 무결성을 검사합니다.
- 실제 사용자 PC의 Edge/브라우저 녹화 및 장시간 실녹화는 이 CI에서 검증하지 않습니다.
