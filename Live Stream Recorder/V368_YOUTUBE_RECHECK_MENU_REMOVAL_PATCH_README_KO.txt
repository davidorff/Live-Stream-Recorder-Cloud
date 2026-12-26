# Live Stream Recorder V368 source overlay

이 패키지는 V367 기반 소스에 사용하지 않는 YouTube 수동 재조회 우클릭 메뉴만 제거한 누적 소스 오버레이입니다. V367 WebRTC 연결 및 진단 로그 절감 변경도 함께 포함합니다.

## 변경 범위
- YouTube 정보 다시 확인 우클릭 메뉴 제거
- 메뉴 전용 콜백 및 메뉴 활성화용 YouTube 대상 검사 제거
- 자동 YouTube 메타데이터 조회, 실패 재시도 백오프, 상태 저장/복원 유지
- Edge Bridge V367 / manifest 0.54.0 유지

## 적용 원칙
- 기존 프로그램 폴더를 백업한 뒤 압축 내부의 `Live Stream Recorder` 경로 구조대로 파일을 덮어씁니다.
- AppData, 브라우저 프로필, 설정, 녹화 파일, 실패 복구 자료는 패키지에 포함되거나 변경되지 않습니다.
- Edge Bridge manifest 및 WebRTC 동작은 변경하지 않습니다.

## 검증 범위
GitHub-hosted Actions에서 소스·구문·회귀 계약 및 ZIP 무결성을 확인합니다. 실제 Windows GUI와 YouTube 재생/녹화는 별도 실기기 검증 대상입니다.
