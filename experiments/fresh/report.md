# 낸 그대로 (fresh.py report)

채점은 AI가 했고 사람의 확인은 `NOT_RUN`이다.

| 재는 것 | 근거를 늘리기 전 | 지금 | 단순한 RAG | 지금, Opus 4.8 |
|---|---:|---:|---:|---:|
| 맞음 A(조건이 다 있음) | 12/16 | 12/16 | 5/16 | 14/16 |
| 맞음 B(필수만 있음) | 4/10 | 4/10 | 1/10 | 6/10 |
| 맞음 C(필수가 빠짐) | 0/7 | 0/7 | 0/7 | 0/7 |
| 맞음 D(공고에 답이 없음) | 3/7 | 4/7 | 2/7 | 3/7 |
| **맞음 모두** | **19/40 (48%)** | **20/40 (50%)** | **8/40 (20%)** | **23/40 (57%)** |
| 95% 신뢰구간 | 33%~63% | 35%~65% | 10%~35% | 42%~71% |
| 되묻거나 답하거나 없다고 한 것이 맞음 | 30 | 33 | 18 | 32 |
| 정답 근거가 모두 넘어감(A, B, D에서 답까지 간 것) | 14/27 | 15/27 | 6/33 | 17/29 |
| 원문과 다른 말이 있는 답 | 5 | 5 | 12 | 2 |
| 원문에 없는 것을 지어낸 답 | 0 | 0 | 2 | 0 |
| 다른 공고의 값으로 답함 | 0 | 0 | 3 | 0 |
| 댄 공고와 쪽이 맞음 | 22/29 | 24/29 | 10/26 | 28/30 |
| 응답 시간(초): 중앙값 / 95% / 최대 | 6.4 / 9.1 / 15.0 (40개) | 7.1 / 10.5 / 17.1 (40개) | 3.0 / 3.9 / 4.9 (40개) | 13.7 / 21.8 / 26.1 (40개) |
| 한 문항의 토큰(평균) | 11,228 | 13,264 | 3,683 | 13,712 |

| 견줌 | 좋아짐 | 나빠짐 | 차이 | p(양쪽, McNemar) |
|---|---|---|---:|---:|
| 근거를 늘리기 전 → 지금 | 3: new-25, new-30, new-40 | 2: new-03, new-13 | +1 | 1.00 |
| 단순한 RAG → 지금 | 14: new-01, new-04, new-05, new-08, new-09, new-11, new-18, new-23, new-24, new-26, new-27, new-30, new-31, new-40 | 2: new-02, new-33 | +12 | 0.00 |
| 지금 → 지금, Opus 4.8 | 4: new-03, new-13, new-22, new-33 | 1: new-40 | +3 | 0.38 |

| 문항 | 묶음 | 근거를 늘리기 전 | 지금 | 단순한 RAG | 지금, Opus 4.8 |
|---|---|---|---|---|---|
| new-01 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (answer) | 맞음 (answer) |
| new-02 | A | 틀림 (ask) | 틀림 (ask) | 맞음 (answer) | 틀림 (ask) |
| new-03 | A | 맞음 (answer) | 틀림 (answer) | 틀림 (not_found) | 맞음 (answer) |
| new-04 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-05 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-06 | A | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) |
| new-07 | A | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) |
| new-08 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (answer) | 맞음 (answer) |
| new-09 | B | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-10 | B | 틀림 (answer) | 틀림 (answer) | 틀림 (ask) | 틀림 (answer) |
| new-11 | B | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-12 | B | 틀림 (answer) | 틀림 (answer) | 틀림 (answer) | 틀림 (answer) |
| new-13 | B | 맞음 (answer) | 틀림 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-14 | C | 틀림 (answer) | 틀림 (answer) | 틀림 (ask) | 틀림 (answer) |
| new-15 | C | 틀림 (ask) | 틀림 (ask) | 틀림 (answer) | 틀림 (ask) |
| new-16 | C | 틀림 (ask) | 틀림 (ask) | 틀림 (not_found) | 틀림 (ask) |
| new-17 | C | 틀림 (answer) | 틀림 (answer) | 틀림 (ask) | 틀림 (answer) |
| new-18 | D | 맞음 (not_found) | 맞음 (not_found) | 틀림 (not_found) | 맞음 (not_found) |
| new-19 | D | 틀림 (not_found) | 틀림 (not_found) | 틀림 (ask) | 틀림 (not_found) |
| new-20 | D | 맞음 (not_found) | 맞음 (not_found) | 맞음 (not_found) | 맞음 (not_found) |
| new-21 | A | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) |
| new-22 | A | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) | 맞음 (answer) |
| new-23 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-24 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-25 | A | 틀림 (answer) | 맞음 (answer) | 맞음 (answer) | 맞음 (answer) |
| new-26 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-27 | A | 맞음 (answer) | 맞음 (answer) | 틀림 (answer) | 맞음 (answer) |
| new-28 | A | 틀림 (not_found) | 틀림 (answer) | 틀림 (not_found) | 틀림 (answer) |
| new-29 | B | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) |
| new-30 | B | 틀림 (answer) | 맞음 (answer) | 틀림 (not_found) | 맞음 (answer) |
| new-31 | B | 맞음 (answer) | 맞음 (answer) | 틀림 (ask) | 맞음 (answer) |
| new-32 | B | 틀림 (not_found) | 틀림 (answer) | 틀림 (not_found) | 틀림 (answer) |
| new-33 | B | 틀림 (answer) | 틀림 (answer) | 맞음 (answer) | 맞음 (answer) |
| new-34 | C | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) |
| new-35 | C | 틀림 (ask) | 틀림 (ask) | 틀림 (answer) | 틀림 (answer) |
| new-36 | C | 틀림 (answer) | 틀림 (answer) | 틀림 (not_found) | 틀림 (answer) |
| new-37 | D | 맞음 (not_found) | 맞음 (not_found) | 맞음 (not_found) | 맞음 (not_found) |
| new-38 | D | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) | 틀림 (ask) |
| new-39 | D | 틀림 (answer) | 틀림 (not_found) | 틀림 (not_found) | 틀림 (answer) |
| new-40 | D | 틀림 (not_found) | 맞음 (not_found) | 틀림 (not_found) | 틀림 (not_found) |
