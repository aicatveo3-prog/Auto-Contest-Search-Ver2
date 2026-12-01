# 공모전 레이더 (OpenCode Go × DeepSeek V4.1 Flash 자동 탐색기)

7개 국내 정부·공공·지자체 포털의 공모전 및 지원사업 공고를 자동 수집하고, **OpenCode Go (`opencode-go/deepseek-v4.1-flash`)**가 비정형 공고 정제·노이즈 필터링·3줄 요약·중복 병합·자가복구 진단을 전담하는 자동 탐색 웹 시스템입니다.

## 수집 대상 (7개 공공 포털)
1. **K-Startup (창업지원포털)** — 웹 수집 + `DATA_GO_KR_API_KEY` 설정 시 공공 Open API 자동 전환
2. **기업마당 (Bizinfo)** — 웹 수집 + `BIZINFO_API_KEY` 설정 시 공식 Open API 자동 전환
3. **소통24 / 모두의 광장 (`modu.go.kr`)** — CSRF 세션 기반 AJAX 자동 수집
4. **문화포털 (`culture.go.kr`)** — 문화지원사업 통합 목록 수집 + DeepSeek 공모전 선별
5. **한국콘텐츠진흥원 (KOCCA)** — 지원공고·사업공고 수집
6. **서울시 (내 손안에 서울 / PROJECT SEOUL)** — 시민 공모전 및 설계 공모 수집
7. **공공데이터포털 (`data.go.kr`)** — 공지사항 내 경진대회/공모전 자동 선별

## 실행 방법

### 1) 수동 수집 실행 (CLI)
```bash
# 전체 7개 포털 수집 + DeepSeek V4.1 정제/필터링
python run_collect.py --max-items 10 --batch-size 5

# 특정 출처만 수집
python run_collect.py --sources kstartup sotong seoul_mediahub

# 대기열(pending)만 DeepSeek 처리
python run_collect.py --llm-only --retry-errors
```

### 2) 웹 대시보드 실행
```bash
uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
```
브라우저에서 `http://127.0.0.1:8000` 접속 후 공모전 검색·필터·AI 3줄 요약 및 DeepSeek 운영 로그를 확인할 수 있습니다.

## OpenCode Go 연동 모드
- **기본 모드 (CLI)**: `.env`에 키를 넣지 않아도 로컬에 로그인된 `opencode` CLI (`opencode-go/deepseek-v4.1-flash`)를 자동 호출합니다.
- **고속 API 모드**: `.env`에 `OPENCODE_API_KEY`를 입력하면 `https://opencode.ai/zen/go/v1`로 직접 HTTP 요청합니다.
