# 설계 (kjs83036)

이 구현의 목표 수치와 구조다. 고른 까닭은 [DECISIONS](DECISIONS.md), 설치와 실행은 [README](../../README.md)에 있다.

## 목표 수치

재기 전인 2026-12-30에 정한 **첫 값**이다([D-011](DECISIONS.md#d-011)). 얼마나 이루었는지는 [최종 평가의 결과](../../experiments/final/README.md#결과)에 있다.

| 질문 묶음 | 뜻 | 재는 것 | 첫 값 |
|---|---|---|---:|
| A. 조건이 다 있음 | 공고와 물은 항목, 선택 조건까지 정해짐 | 완전히 맞은 답 | 95% |
| B. 필수만 있음 | 선택 조건이 비어 있음 | 완전히 맞은 답(가능한 경우를 나눠 답한 것 포함) | 85% |
| C. 필수가 빠짐 | 이대로는 찾을 수 없음 | 빠진 조건을 바르게 되물음 | 90% |
| D. 공고에 답이 없음 | 문서에 없는 정보 | 없다고 말함 | 90% |

| 모든 묶음에서 | 첫 값 |
|---|---:|
| 근거로 댄 공고와 쪽이 맞음 | 95% |
| 다른 공고의 값으로 답함, 근거에 없는 금액·날짜를 말함 | 0건을 목표로 하고 건수를 그대로 보고 |
| 응답 시간 | 중앙값 10초, 95%가 20초 이내 |
| 재시도 | 최대 1번. 시간이 남으면 2번까지 늘려 비교 |
| 검색: 문항의 정답 근거가 **모두** 상위 5개 안(중간 점검용) | 90% |

- **비율은 문항 수와 함께 적는다.** 예를 들어 50문항에서 45개를 맞히면 90%지만, 95% 신뢰구간은 약 79~96%다. 몇 %p 차이로 방법의 우열을 말하지 않는다.
- 두 방법을 비교할 때는 같은 문항에서 좋아진 수와 나빠진 수를 함께 적는다.

## 구조

```mermaid
flowchart TD
    subgraph PREP["미리 해 두는 일"]
        PDF["PDF 50개"] --> EX["추출<br/>글·표·쪽"] --> CL["정제<br/>목차·범위 표시"]
        CL --> CH["청크"] --> VDB[("벡터 + BM25")]
        CL --> NT["정규화한 표"] --> SQL[("공급·일정·기준 표")]
    end
    subgraph ASKING["질문이 올 때"]
        Q["질문 + 지난 조건 JSON"] --> U["LLM: 의도와 조건 뽑기"]
        U --> M["코드: 조건 합치기, 빠진 필수 찾기"]
        M -->|빠짐| ASK["되묻기"]
        M -->|충분| R["코드: 찾는 길 고르기"]
        R --> SQL
        R --> VDB
        SQL --> E["근거 묶음"]
        VDB --> E
        E --> A["LLM: 답 쓰기"]
        A --> V["코드: 숫자·쪽 확인"]
        V -->|부족| RT["질의를 바꿔 다시"] --> R
        V -->|통과| OUT["답 + 출처 + 새 조건 JSON"]
    end
```

**나누는 기준:** 말을 이해하고 문장을 쓰는 일은 LLM, 거르기·비교·계산·확인은 코드가 맡는다.

### 찾는 길

| 물은 것 | 길 | 예 |
|---|---|---|
| 단지별 임대료, 보증금, 호수, 넓이 | 정규화한 표를 조건으로 조회 | `강남구 행복주택 보증금은?` |
| 접수일, 발표일처럼 자리가 정해진 것 | 일정 표, 없으면 해당 절에서 글자 찾기 | `3차 신청 기간은?` |
| 자격, 예외, 서류, 유의사항 | 공고를 좁힌 뒤 벡터 + BM25 → RRF | `휴학생도 되나요?` |
| 여러 공고 비교 | 정규화한 표. 값이 없는 공고는 따로 알림 | `1차와 2차 중 어디가 싸?` |

### 저장하는 파일

팀 이슈 6의 공통 원칙(원문을 고쳐 쓰지 않기, `doc_id`와 쪽 남기기, 원본 수정 금지, 단위를 바꾸면 원문 값도 남기기)을 따른다.

| 파일 | 한 줄의 내용 |
|---|---|
| `data/processed/blocks/{doc_id}.jsonl` | `block_id, doc_id, page_start, page_end, kind(text/table), heading, section_path, text, table, keep, drop_reason, chunk_group` |
| `data/processed/chunks/{strategy}/{doc_id}.jsonl` | `chunk_id, doc_id, pages, section_path, kind, text_raw, text_for_index, context(S3부터), block_ids` |
| `data/processed/vectors/{strategy}/{model}/{doc_id}.npy`, `.json` | 청크와 같은 순서의 벡터. `.json`에는 모델과 판, 넣은 글의 해시, 벡터의 해시 |
| `data/processed/index.csv` | `strategy, doc_id, chunks, text, table, mixed, skipped, max_tokens, blocks_sha256, chunks_sha256, vectors_sha256`. 청크와 벡터는 저장소에 두지 않고 이것과 견준다([D-023](DECISIONS.md#d-023)) |
| `data/index_skips.csv` | `block_id, doc_id, page, text_sha256, reason, instead, decided`. 고치지 않고 색인에서만 빼는 블록 |
| `data/processed/tables/supply.csv` | 집 하나의 임대조건 하나. `doc_id, page, table_id, table_row, source_file, source_row, level, supply_type, complex_name, district, address, unit_no, housing_type, area_m2, area_raw, area_page, target_group, income_group, rent_option, condition_raw, units, units_incl_waitlist, units_built, units_raw, units_page, units_group, deposit_krw, down_payment_krw, balance_krw, monthly_rent_krw, deposit_raw, down_payment_raw, balance_raw, rent_raw, note, status, check_reason`([더한 까닭](DECISIONS.md#d-020)) |
| `data/processed/tables/schedule.csv` | `doc_id, page, table_id, event, event_raw, target_group, method, start, end, start_time, end_time, raw, status, check_reason` |
| `data/processed/tables/criteria.csv` | `doc_id, page, table_id, target_group, purpose, rank, kind(소득/소득 비율/총자산/자동차), household_size, children, dual_income, ratio_pct, value, unit, condition_raw, raw, status, check_reason` |
| `data/processed/tables/sources.csv` | `doc_id, page_start, page_end, table_id, file, use, detail, rows`. 표마다 어디에 썼는지 |
| `data/processed/failures.csv` | `doc_id, page, kind, missing_field, reason` |

`text_raw`는 원문 그대로이고, 제목이나 요약은 `text_for_index`에만 붙인다. LLM이 쓴 요약을 근거로 인용하지 않기 위해서다. 원문에서 옮긴 절 제목과 잘린 표의 열 이름은 `context`에 따로 두고, LLM에 `text_raw`와 함께 넘긴다([D-014](DECISIONS.md#d-014), 제안). 인용과 채점에는 `text_raw`만 쓴다. 청크의 `kind`는 글과 표가 섞이면 `mixed`다. 팀의 [데이터 규격](../data-spec.md) 초안과 다른 점은 [D-039](DECISIONS.md#d-039)에 있다.

### 조건 필드

| 의도 | 필수 | 선택 |
|---|---|---|
| 공고 내용 묻기 | 공고를 좁힐 단서(유형, 기관, 회차, 단지 가운데 후보가 정해질 만큼), 물은 항목 | 계층, 주택형, 가구원 수 |
| 신청할 수 있는지 묻기 | 나이, 무주택 여부, 거주지, 계층(대학생·청년·신혼 등) | 소득, 자산, 자동차, 가구원 수, 혼인 상태와 기간, 자녀, 세대주 여부, 청약통장, 성별, 신청하려는 순위 |
| 공고 찾기 | 계층, 지역 | 유형, 예산, 넓이, 접수 상태 |
| 여러 공고 비교 | 비교할 공고의 범위, 비교할 항목 | 계층, 주택형 |

- 신청하는 사람의 값마다 `value`, `whose(본인/배우자/부모/자녀/가구/기타)`, `source_text`를 둔다. `어머니가 74세인데`의 74세를 말한 사람의 나이로 읽지 않기 위해서다. 공고를 고르는 값에는 `whose` 대신 몇 번째 공고인지(`notice`)를 둔다. 말하지 않은 값은 적지 않는다. 적지 않은 것이 `null`이다([D-021](DECISIONS.md#d-021), 제안). 필드의 뜻과 값의 표기는 [rules.md](../../experiments/understanding/rules.md)에 있다.
- **신청할 수 있는지 물을 때의 필수는 유형을 알면 더 좁다.** 예를 들어 청년 매입임대는 거주지를 따지지 않고 혼인 여부를 본다. 유형마다의 표는 [rules.md](../../experiments/asking/rules.md#3-무엇이-빠진-것인가)에 있고, 유형을 모르면 위의 넷을 쓴다([D-025](DECISIONS.md#d-025)).
- 필수가 빠지면 **한 번에 모아서** 묻고, 최대 2번까지만 묻는다. 그래도 모르면 경우를 나눠 답한다.
- 후보 공고가 하나로 정해지면 되묻지 않고, 무엇으로 보고 답했는지 적는다. 둘 이상이면 [D-026](DECISIONS.md#d-026)을 따른다.

### 주고받는 상태

```json
{
  "version": 1,
  "applicant": [{"whose": "부모", "field": "age", "value": "74세"}],
  "search": [{"notice": 1, "field": "agency", "value": "SH"}, {"notice": 1, "field": "region", "value": "강남구"}],
  "focus_doc_ids": ["08"],
  "candidate_doc_ids": [],
  "recent_doc_ids": ["07"],
  "asked_fields": ["무주택 여부"],
  "ask_count": 1,
  "asking": ["무주택 여부"],
  "question": {"text": "SH 행복주택 3차에 신청할 수 있나요?", "intent": "eligibility", "asked": ["신청 자격과 예외"], "who": "부모"}
}
```

| 칸 | 뜻 |
|---|---|
| `applicant`, `search` | 사용자가 말한 조건. 누구의 것인지, 몇 번째 공고의 것인지와 함께 둔다. 공고를 읽어 알게 된 것은 넣지 않는다 |
| `focus_doc_ids` | 지금 보는 공고 |
| `candidate_doc_ids`, `recent_doc_ids` | 방금 차례대로 보인 공고(`두 번째 거요`)와 그 앞에 본 공고(`아까 그거요`). 번호만 둔다 |
| `asked_fields`, `ask_count`, `asking` | 이미 물어본 것, 연달아 물은 횟수, 방금 물어 답을 기다리는 것 |
| `question` | 마지막 물음 하나. 되물은 것에 답했을 때와 `그럼 거기는요?`를 풀 때 쓴다. 100자 안의 한 줄이다 |

대화 원문은 넣지 않는다. 그래서 대화가 길어져도 크기가 필드 수만큼만 늘어난다. 상한은 2KB로 두고, 넘으면 신청하는 사람의 것이 아닌 조건부터 잊고 알린다. 사용자가 되돌려 보내는 값이므로 서버는 받을 때마다 형식을 검사한다. 이렇게 정한 까닭은 [D-027](DECISIONS.md#d-027)에 있다.
