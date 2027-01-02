# 낸 그대로 (fresh.py report)

채점은 AI가 했고 사람의 확인은 `NOT_RUN`이다.

| 재는 것 | 고치기 전 | 지금 |
|---|---:|---:|
| 맞음 A(조건이 다 있음) | 8/16 | 10/16 |
| 맞음 B(필수만 있음) | 4/10 | 6/10 |
| 맞음 C(필수가 빠짐) | 2/7 | 2/7 |
| 맞음 D(공고에 답이 없음) | 4/7 | 4/7 |
| **맞음 모두** | **18/40 (45%)** | **22/40 (55%)** |
| 95% 신뢰구간 | 31%~60% | 40%~69% |
| 되묻거나 답하거나 없다고 한 것이 맞음 | 29 | 29 |
| 정답 근거가 모두 넘어감(A, B, D에서 답까지 간 것) | 15/26 | 16/26 |
| 원문과 다른 말이 있는 답 | 13 | 9 |
| 원문에 없는 것을 지어낸 답 | 1 | 2 |
| 다른 공고의 값으로 답함 | 0 | 0 |
| 댄 공고와 쪽이 맞음 | 23/26 | 23/25 |
| 응답 시간(초): 중앙값 / 95% / 최대 | 7.4 / 12.6 / 18.3 (40개) | 7.4 / 12.3 / 12.9 (40개) |
| 한 문항의 토큰(평균) | 14,363 | 14,740 |

| 견줌 | 좋아짐 | 나빠짐 | 차이 | p(양쪽, McNemar) |
|---|---|---|---:|---:|
| 고치기 전 → 지금 | 4: re-10, re-12, re-25, re-26 | 0:  | +4 | 0.12 |

| 문항 | 묶음 | 고치기 전 | 지금 |
|---|---|---|---|
| re-01 | A | 틀림 (no_notice) | 틀림 (no_notice) |
| re-02 | A | 맞음 (answer) | 맞음 (answer) |
| re-03 | A | 맞음 (answer) | 맞음 (answer) |
| re-04 | A | 틀림 (answer) | 틀림 (answer) |
| re-05 | A | 틀림 (answer) | 틀림 (answer) |
| re-06 | A | 맞음 (answer) | 맞음 (answer) |
| re-07 | A | 맞음 (answer) | 맞음 (answer) |
| re-08 | A | 맞음 (answer) | 맞음 (answer) |
| re-09 | B | 틀림 (ask) | 틀림 (ask) |
| re-10 | B | 틀림 (answer) | 맞음 (answer) |
| re-11 | B | 틀림 (ask) | 틀림 (ask) |
| re-12 | B | 틀림 (answer) | 맞음 (answer) |
| re-13 | B | 맞음 (answer) | 맞음 (answer) |
| re-14 | C | 틀림 (ask) | 틀림 (ask) |
| re-15 | C | 틀림 (answer) | 틀림 (answer) |
| re-16 | C | 틀림 (answer) | 틀림 (answer) |
| re-17 | C | 틀림 (answer) | 틀림 (answer) |
| re-18 | D | 맞음 (not_found) | 맞음 (not_found) |
| re-19 | D | 틀림 (no_notice) | 틀림 (no_notice) |
| re-20 | D | 맞음 (not_found) | 맞음 (not_found) |
| re-21 | A | 틀림 (answer) | 틀림 (answer) |
| re-22 | A | 맞음 (answer) | 맞음 (answer) |
| re-23 | A | 맞음 (answer) | 맞음 (answer) |
| re-24 | A | 틀림 (no_notice) | 틀림 (no_notice) |
| re-25 | A | 틀림 (answer) | 맞음 (answer) |
| re-26 | A | 틀림 (answer) | 맞음 (answer) |
| re-27 | A | 맞음 (answer) | 맞음 (answer) |
| re-28 | A | 틀림 (ask) | 틀림 (ask) |
| re-29 | B | 틀림 (ask) | 틀림 (ask) |
| re-30 | B | 틀림 (answer) | 틀림 (answer) |
| re-31 | B | 맞음 (answer) | 맞음 (answer) |
| re-32 | B | 맞음 (answer) | 맞음 (answer) |
| re-33 | B | 맞음 (answer) | 맞음 (answer) |
| re-34 | C | 맞음 (ask) | 맞음 (ask) |
| re-35 | C | 맞음 (ask) | 맞음 (ask) |
| re-36 | C | 틀림 (answer) | 틀림 (answer) |
| re-37 | D | 틀림 (not_found) | 틀림 (not_found) |
| re-38 | D | 맞음 (not_found) | 맞음 (not_found) |
| re-39 | D | 틀림 (not_found) | 틀림 (not_found) |
| re-40 | D | 맞음 (not_found) | 맞음 (not_found) |

| 맞음이 갈린 문항 | 고치기 전 → 지금 | 차이가 온 곳 |
|---|---|---|
| re-10 | 좋아짐 | 빠진 근거 고침(넘긴 글) |
| re-12 | 좋아짐 | 빠진 근거 고침(넘긴 글) |
| re-25 | 좋아짐 | 빠진 근거 고침(넘긴 글) |
| re-26 | 좋아짐 | 빠진 근거 고침(넘긴 글) |

답이 달라진 곳: 빠진 근거 고침(넘긴 글) 20, 같음 20
