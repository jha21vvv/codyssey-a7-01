# 임베딩과 저장소 (2026-12-30)

관련: `D-007`, `D-008`. [기준 청크 S0](../chunking/README.md) 790개를 `intfloat/multilingual-e5-small`(384차원, 로컬)로 임베딩해 `data/processed/vectors/S0/`에 적었다. 메모리(NumPy)와 pgvector로 찾아 결과를 견줬다. **검색이 얼마나 맞는지는 여기서 재지 않는다.**

**2026-12-31부터 색인은 공고 50개이고, 청크와 벡터는 저장소에 두지 않는다.** 아래의 수는 모두 공고 5개로 낸 것이다. 그때의 파일은 커밋 `e73100b`에 있다([전의 점수를 다시 내는 법](../notices_50/README.md#전의-점수)).

## 다시 돌리는 법

```sh
uv sync                                                           # 그 뒤 가상환경을 켠다
export PYTHONPATH=src                                             # PowerShell: $env:PYTHONPATH="src"
python -m notice_rag.index build --strategy S0 S3 S5b             # 공고 50개의 청크와 벡터. 서비스가 쓰는 S3만 만들려면 --strategy를 뺀다. 모델이 없으면 처음에 약 0.5GB를 내려받는다
python experiments/embedding/compare_pc.py                        # 이 PC의 벡터가 기준과 같은지
python -m unittest discover -s tests
```

벡터 파일을 한 번 만들면 메모리 검색은 모델과 Docker 없이 돈다. 새 질문을 벡터로 바꿀 때만 모델이 필요하다.

pgvector를 쓰려면 Docker를 켜고 비밀번호를 정한다. 비밀번호는 저장소에 적지 않는다. 볼륨을 처음 만들 때의 비밀번호가 계속 쓰이므로, 잊었으면 볼륨을 지우고 다시 만든다.

```sh
export PGPASSWORD=...                                             # PowerShell: $env:PGPASSWORD="..."
docker compose up -d --wait
python -m notice_rag.pg_store S0 S3 S5b                           # 파일 → DB. 다시 돌리면 지우고 새로 넣는다
python experiments/embedding/compare_store.py S0 S3 S5b           # 메모리 검색과 같은지와 빠르기
docker compose down                                               # 데이터까지 지우려면 -v
```

## 만든 것

| 파일 | 하는 일 |
|---|---|
| [embedding.py](../../src/notice_rag/embedding.py) | 청크와 질문 → 벡터. 512토큰을 넘으면 말없이 자르지 않고 오류를 낸다 |
| [memory_index.py](../../src/notice_rag/memory_index.py) | 메모리에서 모두 견주기. `doc_id`로 공고를 좁힌다 |
| [pg_store.py](../../src/notice_rag/pg_store.py), [compose.yaml](../../compose.yaml) | pgvector에 넣고 찾기. 부르는 법과 돌려받는 꼴이 메모리 검색과 같다. 근사 색인은 만들지 않는다 |
| `data/processed/vectors/S0/multilingual-e5-small/{doc_id}.npy` | 벡터. n번째 줄이 청크 파일의 n번째 줄이다 |
| 같은 곳의 `{doc_id}.json` | 모델과 판, 넣은 글의 해시, 벡터의 해시, 최대 토큰, 만든 환경 |

읽을 때마다 해시를 견준다. 청크를 다시 만들고 벡터를 그대로 두면 오류가 난다. 해시는 파일의 바이트가 아니라 모델에 넣은 글로 셈해, Git이 줄바꿈을 바꾼 PC에서도 같다.

## 고친 문제: 글 끝의 빈칸

`transformers` 5는 이 모델의 토크나이저를 다시 만들어 써서, **글 끝의 빈칸을 4와 다르게 나눈다.** 글자 수로 자른 청크는 빈칸이나 줄바꿈으로 끝나는 일이 많아 790개 중 179개의 토큰이 달랐다. Intel 맥에는 4.57.6을 깔게 되어 있어, 그대로 두면 PC마다 벡터가 달라진다.

| 빈칸으로 끝나는 청크 40개, `transformers` 5.27.1과 4.57.6 | 코사인 최소 | 원소의 최대 차 |
|---|---:|---:|
| 글을 그대로 넣음 | 0.99838 | 1.1e-2 |
| 빈칸을 하나로 모으고 끝을 뗌 | 1.00000 | 6.0e-8 |

그대로 두면 먼저 정한 기준 0.999에도 못 미친다. 그래서 모델에 넣을 때만 빈칸을 모은다. 청크 파일은 바꾸지 않는다. 모은 뒤에는 청크 790개와 개발 문항의 질문 20개가 두 판과 공식 토크나이저 파일에서 모두 같은 토큰이 된다. S0 청킹에서 센 최대 403토큰이 여기서 402인 것도 이 빈칸 하나 때문이다.

라이브러리 판이 다른 환경 둘에서 [compare_env.py](compare_env.py)로 쟀다. 환경마다 `make`를 돌리고 나온 파일 둘을 `compare`에 준다.

```sh
python experiments/embedding/compare_env.py make 새판.npz
python experiments/embedding/compare_env.py compare 새판.npz 옛판.npz
```

## 결과

- **임베딩:** 청크 790개, 384차원, 최대 402토큰. 잘린 입력이 없다. 개발한 PC의 CPU에서 스레드 4개로 1분 43초 걸렸다(두 벌을 함께 돌린 때).
- **같은 PC에서 다시 돌리면:**

  | 무엇을 바꿨나 | 청크 | 결과 |
  |---|---:|---|
  | 아무것도(공고 순서만) | 790 | 비트까지 같다 |
  | 한 번에 넣는 수 32 → 1, 스레드 4 → 1 | 186 | 원소의 최대 차 6.7e-8 |
  | 공고별이 아니라 790개를 한꺼번에 넣음 | 790 | 원소의 최대 차 6.9e-8, 상위 30개의 순위는 모두 같다 |
  | `torch` 2.7.1, `transformers` 4.57.6 | 790 | 원소의 최대 차 7.5e-8. 청크를 질문으로 넣으면 상위 10개는 모두 같고, 상위 30개는 790번 중 1~2번 다르다(두 번 잼) |

  마지막 자리까지 같게 하려면 저장소의 벡터 파일을 쓴다.
- **메모리와 pgvector:** DB의 청크와 벡터는 파일과 비트까지 같다. 볼륨을 지우고 다시 만들어도 결과가 같다. PostgreSQL 17.12, pgvector 0.8.7에서 쟀다.

  | 질문 | 범위 | 순위가 다른 질문 | 갈린 자리의 점수 간격 |
  |---|---|---:|---:|
  | 질문 10개 | 790개 모두 | 3/10 | 최대 3.1e-8 |
  | 청크 790개와 질문 10개 | 상위 30개 | 1/800 | 최대 1.1e-7 |
  | 같은 것, 공고 하나로 좁힘 | 상위 30개 | 0/800 | |
  | 같은 것, 공고 둘로 좁힘 | 상위 30개 | 0/800 | |

  두 저장소의 점수가 1.8e-7까지 다르므로, 그보다 가까운 두 청크는 자리가 바뀔 수 있다. 점수 간격이 1e-6보다 큰 곳에서 갈리면 같지 않다고 본다. DB에서 벡터 두 개를 일부러 맞바꾸면 이 검사가 잡는 것도 보았다.
- **빠르기:** 한 번 찾는 데 메모리 0.65ms, pgvector 3.0ms(상위 30개, 개발한 PC). DB는 메모리를 37MB, 청크 표는 2.8MB를 썼다. Docker Desktop이 쓰는 메모리는 재지 않았다.
- **점수의 폭이 좁다:** 질문 10개와 청크 790개의 점수가 모두 0.77~0.90이고, 1위와 30위의 차이가 0.01~0.03이다. 점수가 몇 이상이면 근거로 본다는 식의 기준은 세우기 어렵다. 검색 실험은 점수 대신 순위로 합치므로 괜찮지만, 기준선 측정에서 근거가 없음을 가릴 때 조심한다.

## 세 PC 견주기

문장 20개([sentences.jsonl](sentences.jsonl), 질문 10개와 청크 10개)의 벡터를 개발한 PC에서 만들어 [reference.npy](reference.npy)에 남겼다. 다른 PC에서는 `python experiments/embedding/compare_pc.py`만 돌리면 된다. 코사인 유사도가 모두 0.999 이상이면 끝낸 값이 0이다.

| PC | 결과 |
|---|---|
| Windows, `torch` 2.14.1, `transformers` 5.27.1 (기준) | 다시 돌려 20/20, 비트까지 같음 |
| 같은 PC, `torch` 2.7.1, `transformers` 4.57.6 | 20/20, 원소의 최대 차 7.5e-8 |
| Intel 맥(`torch` 2.2.2, `transformers` 4.57.6) | `NOT_RUN` |
| 메모리 8GB PC | `NOT_RUN` |

## 확인하지 않은 것

- 다른 두 PC의 벡터(`NOT_RUN`). 라이브러리 판의 차이는 개발한 PC에서 보았지만, Intel 맥의 `torch` 2.2.2와 다른 CPU에서는 돌려 보지 않았다.
- 그때의 `requirements-search.txt`를 빈 환경에 그대로 설치하는 것(`NOT_RUN`. 지금은 `uv sync`로 바뀌었다). 적힌 판은 두 가상환경에 나눠 깔린 것으로 확인했다. 개발한 PC의 `torch`는 GPU도 되는 판(`+cu126`)이고 CPU로만 돌렸다.
- 메모리 8GB PC에서 Docker가 도는지(`NOT_RUN`).
- 검색에서 얼마나 찾는지.
