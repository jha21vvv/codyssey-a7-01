# 전체 실행과 실험의 결과 보기 (#3)

공고 하나로 처음부터 답까지 돌려 보는 노트북 하나와, `experiments/`의 결과를 주제별로 모아 보는 노트북 여섯이다.

2번부터는 점수를 늘어놓기보다 **무엇을 견줬고 왜 지금 것을 골랐는지**를 적었다. 맨 위의 표에 고른 것과 까닭, 얼마나 확실한지가 있고, 끝에는 팀의 다른 구현과 합칠 때 다시 볼 것이 근거가 약한 차례로 있다.

**[전체 실행](1_kjs83036_10_full-run.ipynb)부터 본다.** 파일 이름 앞의 번호가 보는 순서이고, 답이 나오기까지의 차례와 같다(뽑기 → 자르고 찾기 → 조건과 되묻기 → 답). 7번은 나중에 더 견준 방법이다. 앞의 노트북을 돌리지 않아도 뒤의 것이 돌므로 궁금한 것만 열어도 된다.

| 순서 | 노트북 | 무엇을 왜 골랐나 | 모은 실험 |
|---:|---|---|---|
| 1 | [전체 실행](1_kjs83036_10_full-run.ipynb) | 10번 공고의 PDF → 표와 글 → 청크 → 찾기 → 답. 단계마다 고른 까닭으로 가는 링크 | `src/`의 코드 |
| 2 | [표 추출](2_kjs83036_01-50_table-extraction.ipynb) | 왜 Camelot에 PyMuPDF를 더했나, 왜 HWP가 아니라 PDF인가, 금액은 왜 CSV에 두나 | [pdf_tables](../../experiments/pdf_tables/README.md), [extraction](../../experiments/extraction/README.md), [table_source](../../experiments/table_source/README.md), [normalization](../../experiments/normalization/README.md) |
| 3 | [청킹과 검색](3_kjs83036_01-50_chunking-search.ipynb) | 왜 `S3`으로 자르나, 왜 벡터와 BM25를 합치나, 왜 공고를 먼저 좁히나 | [chunking](../../experiments/chunking/README.md), [search](../../experiments/search/README.md), [notices_50](../../experiments/notices_50/README.md), [embedding](../../experiments/embedding/README.md) |
| 4 | [조건과 되묻기](4_kjs83036_01-50_conditions-asking.ipynb) | 왜 LLM은 조건만 뽑고 되묻기는 코드가 정하나, 왜 대화가 아니라 조건만 기억하나 | [understanding](../../experiments/understanding/README.md), [asking](../../experiments/asking/README.md), [memory](../../experiments/memory/README.md) |
| 5 | [답과 평가](5_kjs83036_01-50_answers-eval.ipynb) | 평가마다 무엇이 드러났고 무엇을 고치거나 버렸나, 문항별 답과 채점 | [answering](../../experiments/answering/README.md), [retry](../../experiments/retry/README.md), [final](../../experiments/final/README.md), [fresh](../../experiments/fresh/README.md), [again](../../experiments/again/README.md), [last](../../experiments/last/README.md) |
| 6 | [LLM 비교](6_kjs83036_01-50_llm-comparison.ipynb) | 왜 지금 Haiku 4.5인가, Opus로 되돌리지 않은 까닭 | [llm_choice](../../experiments/llm_choice/README.md) |
| 7 | [멘토가 권한 방법](7_kjs83036_01-50_mentor-methods.ipynb) | grep과 앞뒤 읽기, 요약 붙이기, LLM이 도구 고르기, 점수 붙이기 | [grep_search](../../experiments/grep_search/README.md), [summary_chunks](../../experiments/summary_chunks/README.md), [agentic](../../experiments/agentic/README.md) |

노트북은 출력을 지우고 커밋하므로, 결과를 보려면 전체 실행을 한다. 실행하지 않고 수만 보려면 위의 실험 README를 읽는다.

## 여는 법

[설치](../../docs/setup.md)를 마친 뒤 저장소의 뿌리에서 연다.

```sh
uv run jupyter lab notebooks/kjs83036
```

- **API 키가 필요 없고 토큰을 쓰지 않는다.** 답은 실험 때 받아 둔 것을 읽는다. 직접 물어보는 칸은 전체 실행의 마지막에 하나 있고 꺼 두었다.
- 색인을 미리 만들지 않아도 된다.
- 전체 실행과 청킹 노트북은 처음에 임베딩 모델을 내려받는다. 전체 실행은 PDF를 읽느라 처음에 몇 분 걸리고, 나머지는 1분 안팎이다.
- 점수는 다시 재지 않고 저장된 판정을 센다. 표 추출의 도구 채점과 PC의 벡터 비교만 그 자리에서 다시 돌린다.

[helpers.py](helpers.py)는 일곱이 함께 쓰는 함수다. 파일을 읽고 표와 그림으로 보이는 일만 한다.

`experiments/install`(설치 확인)과 `experiments/agent`(화면과 MCP)는 수가 아니라 화면과 기록이라 노트북을 만들지 않았다. 각 폴더의 README를 본다.
