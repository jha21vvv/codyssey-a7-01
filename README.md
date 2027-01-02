# 공공임대주택 공고문 QA

LH·SH 공공임대주택 모집공고 50개를 근거로 질문에 답하고, 출처 페이지를 함께 보여주는 서비스입니다.

- **작은 질문:** "SH 행복주택 3차 신청 기간은?"
- **큰 질문:** "이전 회차 행복주택 강남구 단지별 보증금과 임대료는?"

> 현재 PDF 추출·전처리 기준을 정하는 단계입니다. 진행 상황은 [#6](https://github.com/jha21vvv/codyssey-a7-01/issues/6)에서 확인할 수 있습니다.

## 시작하기

처음이라면 [개발 환경 가이드](docs/setup.md)를 순서대로 따라 하세요. Git과 uv가 이미 있다면 아래만 실행하면 됩니다.

```bash
git clone https://github.com/jha21vvv/codyssey-a7-01.git
cd codyssey-a7-01
uv sync
uv run jupyter lab
```

## 문서

| 문서 | 내용 |
|---|---|
| [setup.md](docs/setup.md) | 설치와 자주 생기는 문제 (Windows, Mac) |
| [workflow.md](docs/workflow.md) | 이슈부터 PR 머지까지의 순서와 규칙 |
| [data-spec.md](docs/data-spec.md) | 데이터 형식과 전처리 규칙 |
| [planning.md](docs/planning.md) | 서비스 기획서 |
| [requirements.md](docs/requirements.md) | 요구사항 정의서 |
| [architecture.md](docs/architecture.md) | 서비스 구조 |
| [decisions/](docs/decisions/) | 주요 결정과 이유 |
| [assignment.md](docs/assignment.md) | 과제 안내 원문 |
| [kjs83036/](docs/kjs83036/README.md) | kjs83036의 RAG 프로토타입: 실행 방법, 결과, 한계 ([#3](https://github.com/jha21vvv/codyssey-a7-01/issues/3)) |
| [AGENTS.md](AGENTS.md) | AI 코딩 도구가 따를 규칙 (`CLAUDE.md`가 불러옴) |

## 폴더 구조

```text
data/raw/          원본 공고문 PDF (수정 금지)
data/raw/housing_lists/  매입임대 주택목록 첨부 원본 (수정 금지)
data/processed/    코드로 만든 청크와 표
data/metadata.jsonl  공고 50개의 기본 정보
data/housing_lists.jsonl  주택목록 22개의 출처와 파일 정보
src/preprocessing/ 추출, 정제, 청킹 코드
src/notice_rag/    kjs83036 프로토타입의 검색, 답변, 화면 코드
tests/             코드 시험
experiments/       kjs83036 프로토타입의 실험 결과
notebooks/         개인 실험
eval/              평가 질문과 정답
docs/              확정된 내용
```

## 기술 스택

| 구분 | 사용 | 상태 |
|---|---|---|
| 언어, 패키지 관리 | Python 3.12, uv | 확정 |
| 코드 검사, 포맷 | Ruff | 확정 |
| PDF 추출 | PyMuPDF, pdfplumber, Docling | [#7](https://github.com/jha21vvv/codyssey-a7-01/issues/7)에서 비교 중 |
| 임베딩, 검색, LLM, 화면 | - | 미정 |

## 팀원과 역할

| 팀원 | 역할 |
|---|---|
| 미정 | |
| 미정 | |
| 미정 | |
