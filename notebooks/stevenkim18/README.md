# 공고문 표 추출 확인

공고문 50개의 표가 원본대로 추출되는지 확인한 코드와 노트북입니다. 결론은 [결정 문서 002](../../docs/decisions/002-extraction-method.md)에 있습니다.

## 지금 쓰는 파일

| 파일 | 내용 |
|---|---|
| `sh_extract.py` | 50개 공고의 표를 추출하고 자동으로 검사 |
| `page_body.py` | 표에 들어가지 않은 글을 본문으로 모으고 표와 함께 읽는 순서로 놓음 (#22) |
| `full_check.py` | 합계 계산 등 다른 방법으로 한 번 더 검사 |
| `page_check.py` | 공고 하나를 쪽마다 검사하고 본문과 표를 원본과 나란히 보는 HTML을 만듦 (#21, #22). `uv run python notebooks/stevenkim18/page_check.py 38` |
| `stevenkim18_01-50_full-check.ipynb` | 50개 전체 점검 결과. **이 노트북부터 보세요** |

## 확인 기록

| 파일 | 이슈 |
|---|---|
| `stevenkim18_27_table-compare.ipynb`, `stevenkim18_20-39_table-check.ipynb` | #12 |
| `stevenkim18_01-05-45-49_table-check.ipynb` | #13 |
| `stevenkim18_31-33-40-41_table-check.ipynb` | #14 |
| `stevenkim18_23-24-25-50_table-check.ipynb` | #15 |
| `stevenkim18_09-19_table-check.ipynb` | #16 |
| `stevenkim18_06-07-08-42-43-44_table-check.ipynb` | #17 |
| `extract.py`, `review.py` | #12의 두 노트북에서만 씀 |

노트북은 출력을 지우고 커밋하므로, 결과를 보려면 전체 실행을 합니다.
