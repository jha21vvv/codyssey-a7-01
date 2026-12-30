# 데이터 형식과 전처리 규칙

> **초안입니다.** [#7](https://github.com/jha21vvv/codyssey-a7-01/issues/7)의 분석 결과로 확정합니다.

## 공통 규칙

- `data/raw/`의 원본은 수정하지 않습니다.
- `data/processed/`는 손으로 고치지 않습니다. 코드를 고쳐 다시 만듭니다.
- 원문을 요약하거나 고쳐 쓰지 않습니다.
- `doc_id`는 `"08"`처럼 **두 자리 문자열**입니다. 숫자로 읽으면 앞의 0이 사라집니다.
- `page`는 인쇄된 쪽 번호가 아니라 **PDF 파일의 몇 번째 쪽인지**이며 1부터 셉니다.
- 공고명, 기관, 유형, 날짜는 `data/metadata.jsonl`에서 `doc_id`로 찾습니다.

## 주택목록 원본: `data/raw/housing_lists/`

매입임대 공고 22개의 주택별 소재지, 면적, 보증금, 월임대료가 담긴 첨부 파일입니다. 공고문 PDF에는 주택별 금액이 없거나 평균만 있어 따로 받았습니다([#18](https://github.com/jha21vvv/codyssey-a7-01/issues/18)).

- 파일 이름은 `{doc_id}_{기관}_housing_list.{확장자}`입니다. LH 15개는 `xlsx`, SH 7개는 `pdf`입니다.
- 파일 정보는 `data/housing_lists.jsonl`에 한 줄에 하나씩 있으며, `doc_id`로 `data/metadata.jsonl`과 연결합니다.
- 33번은 최종 목록이 아니라 공급예정(참고용) 목록입니다.

| 필드 | 설명 |
|---|---|
| `doc_id`, `agency` | 공고 번호, 기관 |
| `file` | `data/` 기준 파일 경로 |
| `original_name` | 게시글에 올라온 원래 파일 이름 |
| `download_url`, `source_url` | 파일 주소, 공고 게시글 주소 |
| `listed_units` | 목록에 실린 호수 |
| `is_final` | 최종 목록이면 `true`, 공급예정 목록이면 `false` |
| `note` | 참고 사항. 없으면 `null` |
| `collected_date` | 받은 날짜 |
| `sha256` | 원본이 바뀌지 않았는지 확인하는 값 |

## 청크: `data/processed/chunks/{doc_id}.jsonl`

글과 표를 한 줄에 하나씩 저장합니다. 표는 제목, 단위, 각주를 붙인 Markdown으로 씁니다.

| 필드 | 설명 | 예시 |
|---|---|---|
| `chunk_id` | 고유 번호 | `08-p012-01` |
| `doc_id` | 공고 번호 | `08` |
| `page` | 시작 페이지 | `12` |
| `section` | 속한 제목 | `신청 자격` |
| `type` | `text` 또는 `table` | `table` |
| `text` | 내용 | |

## 임대료 표: `data/processed/tables/{doc_id}_rent.csv`

조건에 맞는 단지를 빠짐없이 찾기 위한 데이터입니다. 한 행은 단지, 면적, 계층의 조합 하나입니다.

| 컬럼 | 설명 |
|---|---|
| `doc_id` | 공고 번호 |
| `district` | 자치구 |
| `complex_name` | 단지명 |
| `area` | 공고문에 적힌 주택형 또는 면적 |
| `target` | 계층과 소득 구분 |
| `deposit_raw`, `deposit_krw` | 보증금 원문, 원 단위 숫자 |
| `rent_raw`, `rent_krw` | 월임대료 원문, 원 단위 숫자 |
| `page` | PDF 페이지 |

## 평가 질문: `eval/questions.csv`

| 컬럼 | 설명 |
|---|---|
| `question`, `answer` | 질문과 사람이 확인한 정답 |
| `doc_id`, `pages` | 근거 공고와 페이지. 여러 개는 `;`로 구분 |
| `question_type` | `text`, `table`, `multi_page`, `compare`, `unanswerable` |

## #7에서 정할 것

- [ ] 기본 추출 도구와 보조 도구
- [ ] 여러 쪽에 걸친 청크와 표의 페이지 표시 방법
- [ ] CSV로 구조화할 표와 컬럼
- [ ] 표 검수 방법
- [ ] 쪽 번호가 없는 엑셀 주택목록의 근거 위치 표시 방법
