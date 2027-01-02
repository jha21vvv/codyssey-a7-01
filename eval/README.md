# 평가 문항

관련: `D-005`, `D-011`, `D-012`, `D-024`.

| 파일 | 내용 |
|---|---|
| [dev_questions.jsonl](dev_questions.jsonl) | 개발용 20문항. 공고 5개(08, 13, 25, 27, 45)에서 4개씩. AI가 썼고 사람이 모두 확인했다 |
| [dev_questions_2.jsonl](dev_questions_2.jsonl) | 개발용 60문항. 떼어 두지 않은 공고 37개에서 냈다. **AI만 확인했다(사람 확인 전).** `split`이 `tune`인 40개는 고치며 보고, `check`인 20개는 한 번만 쟀다([결과](../experiments/retry/README.md)) |
| [fresh_questions.jsonl](fresh_questions.jsonl) | 새로 쓴 40문항. 공고 50개에서 냈고 한 번 쟀다([결과](../experiments/fresh/README.md)). **AI만 확인했다([기록](reviews/fresh_2027-01-01.md), 사람 확인 전).** 이제 이미 본 문항이다 |
| [find_questions.jsonl](find_questions.jsonl) | 근거 찾기만 재는 40문항. 정답의 근거가 LLM에 넘어가는지만 셌고 답은 받지 않았다. **AI가 쓰고 확인했다(사람 확인 전).** 이제 이미 본 문항이다 |
| [again_questions.jsonl](again_questions.jsonl) | 새로 쓴 40문항. 공고 50개에서 냈고 한 번 쟀다([결과](../experiments/again/README.md)). **AI만 확인했다([기록](reviews/again_2027-01-01.md), 사람 확인 전).** 이제 이미 본 문항이다 |
| [last_questions.jsonl](last_questions.jsonl) | 마지막으로 새로 쓴 40문항. 공고 50개에서 냈고 한 번 쟀다([결과](../experiments/last/README.md)). **AI만 확인했다([기록](reviews/last_2027-01-02.md), 사람 확인 전).** 이제 이미 본 문항이다 |
| `seek_questions.jsonl`(이 저장소에 없음) | **아직 열지 않은 40문항**. 공개하면 처음 보는 문항으로 쓸 수 없어 저장소 밖에 둔다. 찾는 글을 다음에 고칠 때 코드를 굳힌 뒤 한 번만 쓴다. 그 전에는 읽지도 검색하지도 않는다. 공고 41개에서 냈고 호수를 묻는 것은 없다. 쓴 AI 둘만 보았고, 인용문이 적은 쪽에 있는지만 기계로 확인했다. 정답의 확인과 조건 읽기는 하지 않았다. sha256은 `942cc0b7d9576119d85812572cdf13c027f6bab9d6790709369568ac8e59dbf2`다 |
| [dev_dialogues.jsonl](dev_dialogues.jsonl) | 이어지는 대화 10개(사용자의 말 45번). AI만 확인했다(사람 확인 전) |
| [new_dialogues.jsonl](new_dialogues.jsonl) | 대화 기억 실험에서 처음 보는 말로 한 번 재려고 다른 AI가 쓴 대화 5개(18번). 조건과 되물을 것의 정답만 있고 답은 없다. 정답을 다시 확인하지 않았다. **2027-01-01에 이미 재고 읽었다.** 이제 처음 보는 대화가 아니다([결과](../experiments/memory/README.md#새-대화)) |
| [final_questions.sha256.json](final_questions.sha256.json) | 최종 50문항과 대화 5개의 sha256과 수. 2027-01-01에 최종 평가에서 열어 재었고 파일은 이제 `eval/final_questions.jsonl`과 `eval/final_dialogues.jsonl`에 있다. **이미 본 문항이다.** 고친 뒤 다시 잰 값은 그렇게 적는다 |
| [question_rules.md](question_rules.md) | 문항을 쓰고 확인하는 규칙. 쓰기 전에 정했다 |
| [table_questions.jsonl](table_questions.jsonl) | PDF와 HWP를 견줄 때 쓸 표 문항 50개. 개발 문항과 섞지 않는다. 사람이 모두 확인했다([기록](reviews/table_2026-12-31.md), [뽑은 방법과 검토](../experiments/table_source/README.md)) |
| [reviews/](reviews/) | 확인한 기록. [개발 20문항](reviews/dev_2026-12-30.md)과 [표 50문항](reviews/table_2026-12-31.md)은 사람이, [개발 60문항과 대화 10개](reviews/dev_2_2027-01-01.md)는 AI가 했다. 사람이 볼 것을 [AI가 먼저 본 기록](reviews/ai_check_2027-01-02.md)에는 정답과 채점에서 찾은 흠이 있다 |
| [final_notices.json](final_notices.json) | 최종 문항을 낼 공고 10개와, 비슷해서 함께 떼어 둔 공고 3개. 개발 문항과 검색을 맞추는 데 쓰지 않는다 |
| `check_questions.py` | 인용문이 그 쪽(또는 주택목록의 그 줄)에 있는지, 금액·날짜·호수가 인용문에 있는지, 대화의 조건이 이어지는지 검사 |
| `split_dev.py` | 개발 60문항을 `tune`과 `check`로 나눈 방법. 한 번만 돌렸다 |
| `blind_check.py` | 답을 가리고 읽은 것을 정답과 견주기([쓰는 법](#ai가-가리고-읽기)) |
| `checked.py` | 사람의 확인과 AI만의 확인을 나눠 세기 |
| `review_sheet.py` | 사람이 확인할 화면(HTML) 만들기 |
| `score_search.py` | 검색 점수 내기. 확인한 문항만 재고, 사람이 확인한 수와 AI만 확인한 수를 나눠 찍는다([채점의 약속](../experiments/search/README.md#채점의-약속)) |
| `run_answers.py`, `score_answers.py` | 답을 받아 저장하기, 채점하기([결과](../experiments/answering/README.md)) |
| `pick_final.py` | 최종 공고를 뽑은 방법. 한 번만 돌렸다 |
| [condition_dev.jsonl](condition_dev.jsonl), [condition_questions.jsonl](condition_questions.jsonl) | 의도와 조건의 정답. 앞의 것은 있던 문항 40개에, 뒤의 것은 조건만 재려고 새로 쓴 40문항에 달았다. 공고의 내용을 묻는 답은 없다([규칙](../experiments/understanding/rules.md)) |
| [asking_labels.jsonl](asking_labels.jsonl) | `condition_questions.jsonl` 40문항에서 무엇을 되물어야 하는지. `docs`는 가리키는 공고, `doubt`는 정답을 단 AI가 망설인 까닭이다. AI만 확인했다([규칙](../experiments/asking/rules.md)) |
| `run_conditions.py`, `score_conditions.py` | 의도와 조건을 뽑아 저장하기, 채점하기([돌리는 법](../experiments/understanding/README.md)) |

## 한 문항의 형식

| 이름 | 뜻 |
|---|---|
| `group` | A 조건이 다 있음 / B 선택 조건이 비어 있음 / C 필수 조건이 빠짐 / D 공고에 답이 없음. 개발은 9/5/3/3과 26/15/9/10, 최종은 20/12/9/9 |
| `topic` | 질문 항목 10가지 가운데 하나 |
| `given`, `missing` | 질문에 있는 조건, 되물어야 할 조건(C만) |
| `answer`, `must_include` | 정답, 답에 꼭 들어갈 값. 채점은 `must_include`로 한다 |
| `evidence` | `doc_id`, `page`, `quote`(원문 그대로) |
| `absent_terms` | 공고에 정말 없는지 찾아볼 낱말(D만) |
| `table` | 표 문항에만 있다. 표 번호, 종류, 묶음, 쪽, 줄·열 이름이 적힌 곳, 모자란 수를 채우려고 더한 것인지(`spare`) |
| `author`, `checked_by`, `checked_on` | 쓴 이, 확인한 이와 날짜. **`checked_by`가 비어 있는 문항은 점수에 넣지 않는다.** `AI(사람 확인 전)`은 AI만 확인했다는 뜻이고, 채점 코드가 사람의 확인과 나눠 찍는다 |
| `split`, `candidates`, `calc`, `evidence`의 `file`·`row`, 대화의 `turns` | [규칙의 4절](question_rules.md#4-형식) |

금액은 원문의 단위(천원)를 `must_include`에 그대로 두고, `answer`에는 사람이 읽기 쉬운 말로 적는다. 같은 값이면 어느 쪽으로 답해도 맞다. 답을 만드는 코드는 이 폴더를 읽지 않는다.

**매입임대의 주택목록(LH xlsx, SH pdf)이 근거인 문항**은 `score_search.py`와 `run_answers.py`가 뺀다. 색인에는 공고문만 있어 검색으로 찾을 수 없기 때문이다. 개발 60문항에서는 `dev-59`, `dev-60`, `dev-67`이 그렇고 대화에서는 `dlg-07`이 그렇다. 대화는 [experiments/memory](../experiments/memory/README.md)의 `measure.py`로 돌리고 센다.

## 검사와 확인

```sh
uv sync                                   # 그 뒤 가상환경을 켠다
python eval/check_questions.py eval/dev_questions.jsonl eval/table_questions.jsonl eval/dev_questions_2.jsonl eval/dev_dialogues.jsonl
python eval/split_dev.py
python eval/review_sheet.py eval/dev_questions_2.jsonl review_1.html --part 1/4      # 2/4, 3/4, 4/4도 같다. 15문항씩
python eval/review_sheet.py eval/dev_dialogues.jsonl review_talk_1.html --part 1/3 --title "개발 대화 확인"
```

만든 HTML은 커밋하지 않는다. 대화는 차례마다 한 칸이고 앞에서 한 말을 함께 보인다. 주택목록이 근거이면 쪽 그림 대신 그 줄을 표로 보인다.

최종 50문항의 화면도 같다. 2027-01-01에 쟀으므로 이제 봐도 된다.

```sh
python eval/review_sheet.py eval/final_questions.jsonl review_final_1.html --part 1/4 --title "최종 문항 확인"
python eval/review_sheet.py eval/final_dialogues.jsonl review_final_talk.html --title "최종 대화 확인"
```

받은 답의 채점 가운데 점수를 가른 8문항과 정할 규칙 3개를 볼 화면은 `python eval/grading_sheet.py 나올파일.html`로 만든다. 어느 방법의 답인지와 AI의 판정은 두 답을 모두 누른 뒤에 보인다.

확인할 화면은 금액, 날짜, 시각, 호수가 답인 문항(A, B)의 답과 노란 칠을 가린다. 원문에서 읽은 값을 적고 `맞춰 보기`를 누르면 화면이 견준 뒤 답을 보인다. 처음 적은 값은 고칠 수 없고 결과에 함께 남는다. 적은 값이 답과 같으면 `맞음`으로 표시하고(결과에 `값이 같아 자동`), 다르면 사람이 단추를 고른다. 나머지 문항은 답을 보고 고른다. 무엇을 적을지 알 수 있게 `must_include`의 값에는 이름을 붙인다(`보증금 84,960천원`).

표 문항은 종류를 가리지 않고 답을 모두 가린다. 긴 문장인 답은 적지 않고, 원문에서 찾은 뒤 `답 보기`를 누른다. 노란 칠은 근거가 된 줄, 빨간 테두리는 답이 된 값, 파란 칠은 줄과 열의 이름이다. 앞쪽에서 이어진 표는 머리글이 있는 쪽도 함께 보인다. `--part 1/3`으로 나눠 볼 수 있다.

확인할 화면에는 일부러 틀리게 바꾼 답 2개를 섞는다(`--planted`). 확인하는 사람이 이것을 찾아내는지로 확인 방법이 믿을 만한지 본다. 어느 문항인지는 확인이 끝난 뒤에만 기록에 적는다.

## AI가 가리고 읽기

사람 대신 AI가 확인할 때 `blind_check.py`를 쓴다. 쓰는 AI, 읽는 AI, 가리는 AI가 서로 다르다([규칙의 5절](question_rules.md#5-확인하는-법)). 순서는 `check_questions.py` → `sheet`(질문만 남긴다) → AI가 읽는다 → `plant`(틀린 답을 섞는다) → `compare`(견준다) → AI가 가린다 → `settle`(판정을 모은다)이고, D는 `absent`로 낱말을 한 번 더 찾는다. 인자는 파일 맨 위에 있다. 화면에는 수만 찍고, 번호와 까닭은 `--list`를 줄 때만 찍는다.
