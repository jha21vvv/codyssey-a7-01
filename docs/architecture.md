# 서비스 구조

> 초안입니다. 기술은 실험 결과에 따라 정합니다.

```mermaid
flowchart TD
    PDF[공고문 PDF 50개] --> PRE[추출과 전처리]
    PRE --> CH[글과 표 청크]
    PRE --> TB[임대료 표 CSV]
    META[metadata.jsonl] --> SEL

    Q[사용자 질문] --> SEL[질문 유형과 공고 찾기]
    SEL -->|설명, 자격, 서류| RET[청크 검색]
    SEL -->|단지 목록, 금액| TAB[표 조건 조회]
    CH --> RET
    TB --> TAB
    RET --> LLM[LLM 답변 생성]
    TAB --> LLM
    LLM --> ANS[답변과 출처]
```

임대료 질문을 따로 처리하는 이유는 검색이 비슷한 조각 몇 개만 가져와 일부 단지가 빠질 수 있기 때문입니다.
