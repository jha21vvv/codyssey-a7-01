"""남긴 답과 판정으로 모든 수를 세어 표로 낸다. 세는 법은 rules.md의 4~6절이다. LLM을 부르지 않는다.

    python experiments/final/report.py                                    # 화면에 보이고 report.md와 numbers.json에 남긴다
    python experiments/final/report.py --judged judged.jsonl judged_fixed.jsonl --gold 고친_정답.jsonl --tag _fixed          # 사람이 정답을 고친 뒤. 뒤의 판정이 앞의 것을 바꾼다

다 돌지 않았으면 성능을 말하는 표를 내지 않고, 어디까지 했는지만 적는다.
"""
import argparse
import contextlib
import importlib.util
import io
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

import grade
from grade import CAUSES, item_of, turns_as_items
from run import AS_OF, CALLS, FAILS, FROZEN, OTHER, OURS, PLAIN, ROOT, RUNS, STAGES, TURNS, frozen_problems, open_items, over, place_of, read, sealed_problems, tokens, values_lost
from notice_rag.held import listed
from notice_rag.notices import Catalog

TARGET = {"A": 0.95, "B": 0.85, "C": 0.90, "D": 0.90}          # docs/kjs83036/DESIGN.md의 목표 수치, D-011
MEANING = {"A": "조건이 다 있음", "B": "필수만 있음", "C": "필수가 빠짐", "D": "공고에 답이 없음"}
SOURCE, MIDDLE, LATE, AGAIN = 0.95, 10, 20, 1          # 출처, 응답 시간의 중앙값과 95%(초), 다시 찾기의 최대
STATUS = {"A": "answer", "B": "answer", "C": "ask", "D": "not_found"}
NAMES = {"ours": "우리 방법", "simple": "단순한 RAG"}


# ---- 통계

def wilson(k, n, z=1.959964):
    """비율의 95% 신뢰구간(Wilson)"""
    if not n:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    middle, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, middle - half), min(1.0, middle + half)


def mcnemar(better, worse):
    """좋아진 수와 나빠진 수 → 양쪽 정확한 p. 둘 다 0이면 1이다."""
    n = better + worse
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(better, worse) + 1)) / 2**n)


def rank(values, q):
    """작은 것부터 세어 q의 자리에 오는 값(nearest rank). 50개의 95%는 48번째다."""
    s = sorted(values)
    return s[max(0, math.ceil(q * len(s)) - 1)]


def share(k, n):
    return f"{k}/{n} ({k / n:.0%})" if n else "0/0"


def span(k, n):
    lo, hi = wilson(k, n)
    return f"{lo:.0%}~{hi:.0%}" if n else ""


def versus(k, n, target):
    if not n:
        return "문항 없음"
    lo, hi = wilson(k, n)
    return ("목표 이상" if k / n >= target else "**못 미침**") + (", 구간 안에 목표가 있음" if lo <= target <= hi else ", 구간 밖")


def source_ok(item, row):
    """정답 근거의 공고만 댔고 쪽이 하나라도 겹치는지. C이거나 출처를 대지 않았으면 None. 주택목록에서 온 근거에는 쪽이 없어 공고만 본다(재시도 실험은 이것을 틀림으로 셌다).
    sources는 공고마다 쪽을 모은 것이라, 쪽이 없는 표를 함께 댄 것은 no_page로 안다."""
    if item["group"] == "C" or not row.get("sources") or not item["evidence"]:
        return None
    gold = {e["doc_id"]: {x["page"] for x in item["evidence"] if x["doc_id"] == e["doc_id"] and x.get("page")} for e in item["evidence"]}
    listed_in_file = {e["doc_id"] for e in item["evidence"] if "file" in e}
    near = lambda s: bool(gold[s["doc_id"]] & set(s["pages"])) or (s["doc_id"] in listed_in_file and (not s["pages"] or not gold[s["doc_id"]] or s["doc_id"] in row.get("no_page", [])))
    return all(s["doc_id"] in gold for s in row["sources"]) and any(near(s) for s in row["sources"])


# ---- 따로 세는 것

def two_years(item, catalog):
    """해를 말하지 않아 같은 이름의 두 해가 걸리는 되묻기 문항인지. 공고 목록의 이름만 본다."""
    some = [catalog.notices[d] for d in item.get("candidates") or [] if d in catalog.notices]
    return item["group"] == "C" and any(a.series == b.series and a.round == b.round and a.year != b.year for a in some for b in some)


def one_left(item, row, catalog):
    """D-026대로 접수가 끝나지 않은 하나로 답했는지: 되묻지 않았고, 후보 가운데 본 것이 하나뿐이고, 그것만 접수가 끝나지 않았다."""
    seen = set(row.get("doc_ids") or []) & set(item.get("candidates") or [])
    live = {d for d in item.get("candidates") or [] if (n := catalog.notices.get(d)) and n.period and n.period[1] >= AS_OF.isoformat()}
    return row.get("action") != "ask" and len(seen) == 1 and seen == live


def other_year(item, row, catalog):
    """되묻기 문항이 아닌데, 이름과 회차가 같고 해만 다른 공고로 답했는지"""
    gold = {e["doc_id"] for e in item["evidence"]}
    wrong = set(row.get("doc_ids") or []) - gold
    same = lambda a, b: a.series == b.series and a.round == b.round and a.year != b.year
    return item["group"] != "C" and any(same(catalog.notices[a], catalog.notices[b]) for a in wrong for b in gold if a in catalog.notices and b in catalog.notices)


def where_from(item):
    docs = {e["doc_id"] for e in item["evidence"]} | set(item.get("candidates") or [])
    return "모두 떼어 둔 공고" if docs and docs <= listed() else "떼어 둔 것과 나머지가 섞임" if docs & listed() else "나머지 공고만"


# ---- 문항

def table(head, rows):
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head) + "\n" + "\n".join("| " + " | ".join(str(c) for c in r) + " |" for r in rows) + "\n")


def times(rows):
    """응답 시간. API가 저장해 둔 답이 섞인 것은 뺀다. 답이 나오지 않은 것도 멈출 때까지 걸린 시간으로 넣는다 → {이름: (수, 중앙값, 95%, 최대, 20초 안에 든 수)}"""
    fresh = [r for r in rows if not r["cached"]]
    out = {}
    for name, some in (("모두", fresh), ("답까지 간 것", [r for r in fresh if any(c["kind"] == "답" for c in r["calls"])]), ("답을 LLM이 쓰지 않은 것", [r for r in fresh if all(c["kind"] != "답" for c in r["calls"])])):
        if some:
            s = [r["seconds"] for r in some]
            out[name] = (len(s), statistics.median(s), rank(s, 0.95), max(s), sum(x <= LATE for x in s))
    return out


def questions(items, rows, judged, catalog, numbers):
    """rows는 {방법: {번호: 답}}, judged는 {(방법, 번호): 판정}"""
    right = lambda m, i: "error" not in rows[m][i] and judged[m, i]["correct"]
    methods = [m for m in rows if len(rows[m]) == len(items)]
    print("## 1. 묶음마다의 맞음\n")
    for m in methods:
        print(f"**{NAMES[m]}**\n")
        lines = []
        for g in ("A", "B", "C", "D", "모두"):
            some = [i for i in items if g in ("모두", items[i]["group"])]
            k = sum(right(m, i) for i in some)
            numbers[f"{m}.{g}"] = [k, len(some)]
            lines.append([g + (f". {MEANING[g]}" if g in MEANING else ""), share(k, len(some)), span(k, len(some)), f"{TARGET[g]:.0%}" if g in TARGET else "", versus(k, len(some), TARGET[g]) if g in TARGET else ""])
        absent = [i for i in items if items[i]["group"] == "D"]
        k = sum("error" not in rows[m][i] and judged[m, i]["said_absent"] for i in absent)
        numbers[f"{m}.D_said"] = [k, len(absent)]
        lines.append(["참고: D를 목표 수치의 뜻대로 세면(`없다고 말함`)", share(k, len(absent)), span(k, len(absent)), f"{TARGET['D']:.0%}", versus(k, len(absent), TARGET["D"])])
        table(["묶음", "맞음", "95% 구간(Wilson)", "목표", "견줌"], lines)
    print("한 묶음이 9~20문항이라 한 문항이 5~11%p다. 구간 안에 목표가 있으면 목표를 넘은 것도 못 미친 것도 우연일 수 있다. D의 줄은 함께 알려야 하는 말까지 있어야 맞음이고 이것이 주로 보는 수다. 목표 수치는 `없다고 말함`에 목표를 정했으므로 그대로 센 것을 참고로 둔다.\n\n## 2. 모든 묶음에서\n")
    cells, targets = {}, {}                                            # 재는 것 → {방법: 수}. 답을 LLM이 쓰지 않은 것처럼 한쪽에만 있는 줄이 있다

    def put(m, label, target, value):
        targets.setdefault(label, target)
        cells.setdefault(label, {})[m] = value

    for m in methods:
        mine = rows[m]
        ok = [s for i in items if (s := source_ok(items[i], mine[i])) is not None]
        flag = lambda f: sum("error" not in mine[i] and judged[m, i][f] for i in items)
        again = [r for r in mine.values() if r.get("retry")]
        numbers |= {f"{m}.source": [sum(ok), len(ok)], f"{m}.other_notice": flag("other_notice"), f"{m}.invented": flag("invented"), f"{m}.warnings": sum(bool(r.get("warnings")) for r in mine.values()), f"{m}.blocked": sum(bool(r.get("blocked")) for r in mine.values()),
                    f"{m}.retry": len(again), f"{m}.times": times(mine.values()), f"{m}.status": sum(mine[i].get("action") == STATUS[items[i]["group"]] for i in items), f"{m}.tokens": sum(tokens(r["calls"]) for r in mine.values())}
        put(m, "근거로 댄 공고와 쪽이 맞음(출처를 댄 A·B·D의 답)", f"{SOURCE:.0%}", f"{share(sum(ok), len(ok))}, {span(sum(ok), len(ok))}. {versus(sum(ok), len(ok), SOURCE)}")
        put(m, "다른 공고의 값으로 답함(채점자)", "0", flag("other_notice"))
        put(m, "(라) 근거에 없는 금액·날짜·비율을 내보낸 답(코드)", "0", numbers[f"{m}.warnings"])
        put(m, "(라) 원문에 없는 값이나 사실을 말한 답(채점자)", "0", flag("invented"))
        put(m, "(라) 근거에 없는 값을 코드가 막은 답", "", numbers[f"{m}.blocked"])
        put(m, "상태가 맞음(답함, 되물음, 없다고 함)", "", share(numbers[f"{m}.status"], len(items)))
        for name, (n, middle, late, most, k) in numbers[f"{m}.times"].items():
            goal = f". 중앙값 {'목표 안' if middle <= MIDDLE else '**못 미침**'}, 95% {'목표 안' if late <= LATE else '**못 미침**'}" if name == "모두" else ""
            put(m, f"응답 시간(초), {name}: 중앙값 / 95% / 최대", f"{MIDDLE} / {LATE}" if name == "모두" else "", f"{middle:.1f} / {late:.1f} / {most:.1f} ({n}개, {LATE}초 안 {k}개){goal}")
        listing = lambda some: f"{len(some)}: {', '.join(some)}" if some else "0"
        put(m, "응답 시간에서 뺀 문항(API가 저장해 둔 답, 입력 0)", "", listing([i for i in items if i in mine and mine[i]["cached"]]))
        put(m, "오래 기다리다 끊긴 적이 있는 문항(버린 시간도 더함)", "0", listing([f"{i}({mine[i]['late']:.0f}초)" for i in items if i in mine and mine[i].get("late")]))
        put(m, "다시 찾은 문항 / 한 문항에서 가장 많이", f"최대 {AGAIN}번", f"{len(again)} / {max(0, max(sum(c['kind'] == '답' for c in r['calls']) for r in mine.values()) - 1)}번")
        put(m, "다시 찾은 답을 씀", "", sum(bool(r["retry"].get("taken")) for r in again))
        put(m, "답이 나오지 않음(틀림으로 셈)", "0", sum("error" in r for r in mine.values()))
        put(m, "토큰: 문항마다 평균 / 모두", "", f"{numbers[f'{m}.tokens'] / len(items):,.0f} / {numbers[f'{m}.tokens']:,}")
    table(["재는 것", "목표", *(NAMES[m] for m in methods)], [[label, targets[label], *(some.get(m, "") for m in methods)] for label, some in cells.items()])
    print("## 3. 단순한 RAG와 견줌\n")
    both = sorted(set(rows["ours"]) & set(rows["simple"]))
    if not both:
        print("단순한 RAG는 `NOT_RUN`이다.\n")
    else:
        if len(both) < len(items):
            print(f"**단순한 RAG는 {len(both)}문항까지만 돌았다.** 결과를 보지 않고 미리 섞은 차례의 앞쪽이다. 아래는 그 문항만의 수다.\n")
        lines = []
        for g in ("A", "B", "C", "D", "모두"):
            some = [i for i in both if g in ("모두", items[i]["group"])]
            a, b = [right("simple", i) for i in some], [right("ours", i) for i in some]
            up, down = sum(y and not x for x, y in zip(a, b)), sum(x and not y for x, y in zip(a, b))
            numbers[f"pair.{g}"] = [up, down, mcnemar(up, down)]
            lines.append([g, share(sum(a), len(a)), share(sum(b), len(b)), up, down, f"{mcnemar(up, down):.3f}"])
        table(["묶음", "단순한 RAG", "우리 방법", "좋아짐", "나빠짐", "McNemar p(정확, 양쪽)"], lines)
        moved = lambda x: ", ".join(i for i in both if right("ours", i) == x and right("simple", i) != x) or "없음"
        print(f"좋아진 문항: {moved(True)}\n\n나빠진 문항: {moved(False)}\n\n주로 보는 것은 `모두`의 줄 하나다. 묶음마다의 p는 수가 적어 참고로만 적는다.\n")
    print("## 4. 따로 세는 것\n\n맞음의 수는 바꾸지 않는다.\n")
    mine = rows["ours"]
    years = [i for i in items if two_years(items[i], catalog)]
    ga = [i for i in years if one_left(items[i], mine[i], catalog) and not right("ours", i)]
    few = [i for i in items if items[i]["group"] == "C" and 2 <= len(items[i].get("candidates") or []) <= 3]
    na = [i for i in few if mine[i].get("action") != "ask" and len(set(mine[i].get("doc_ids") or []) & set(items[i]["candidates"])) >= 2]
    da = [i for i in absent if not right("ours", i) and "error" not in mine[i] and judged["ours", i]["said_absent"] and not any(judged["ours", i][f] for f in ("wrong_claim", "other_notice", "invented"))]
    said = [i for i in absent if "error" not in mine[i] and judged["ours", i]["said_absent"]]
    year = [i for i in items if other_year(items[i], mine[i], catalog)]
    numbers |= {"가": ga, "나": na, "다": da, "D에서 없다고 말함": len(said), "해만 다른 공고": year}
    named = lambda some: f"{len(some)}: {', '.join(some)}" if some else "0"
    table(["", "무엇", "수"], [["(가)", f"두 해의 공고가 걸리는데 접수가 끝나지 않은 하나로 답해 틀림(그런 문항 {len(years)}개 가운데)", named(ga)], ["", "되묻기 문항이 아닌데 해만 다른 공고로 답함", named(year)],
                               ["(나)", f"후보가 2~3개인데 되묻지 않고 나눠 답함(그런 문항 {len(few)}개 가운데)", named(na) + f". 채점자가 모두 나눠 답했다고 본 것 {sum(judged['ours', i]['split_all'] for i in na if 'error' not in mine[i])}"],
                               ["(다)", "D에서 없다고는 말했고 틀린 말도 없으나, 함께 알려야 하는 말이 빠져 틀림", named(da)], ["", "D에서 없다고 말한 것(목표와의 견줌은 1절의 `참고` 줄)", share(len(said), len(absent))]])
    print("**(마) 떼어 둔 공고 13개에서 나온 문항과 나머지**\n")
    froms = {w: [i for i in items if where_from(items[i]) == w] for w in ("모두 떼어 둔 공고", "떼어 둔 것과 나머지가 섞임", "나머지 공고만")}
    table(["문항의 공고", *(NAMES[m] for m in methods)], [[w, *(share(sum(right(m, i) for i in some), len(some)) + (f", {span(sum(right(m, i) for i in some), len(some))}" if some else "") for m in methods)] for w, some in froms.items()])
    numbers["마"] = {w: [sum(right("ours", i) for i in some), len(some)] for w, some in froms.items()}
    if not froms["나머지 공고만"]:
        print("나머지 공고만의 문항이 없어 이 문항 안에서는 견줄 수 없다. 개발 공고로 만든 `check` 20문항의 수를 README에 나란히 적되, 문항이 다르므로 차이를 공고의 탓으로 말하지 않는다.\n")


def why_wrong(items, rows, judged, given, numbers):
    print("**(바) 틀린 까닭**\n")
    counts, detail = {}, []
    for m, mine in rows.items():
        for i, r in mine.items():
            j = judged.get((m, i))
            if "error" not in r and j and j["correct"]:
                continue
            guess, set_by = grade.hint(items[i], r, j), given.get((m, i))
            cause = set_by["cause"] if set_by else guess
            counts.setdefault(m, Counter())[cause] += 1
            detail.append([NAMES[m], i, items[i]["group"], cause, "AI가 원문을 보고 달았음" if set_by else "**코드의 어림**", (set_by or {}).get("why", "") or " / ".join((j or {}).get("why", []))[:120]])
    numbers["바"] = {m: dict(c) for m, c in counts.items()}
    table(["까닭", *(NAMES[m] for m in rows)], [[c, *(counts.get(m, Counter())[c] for m in rows)] for c in CAUSES])
    table(["방법", "문항", "묶음", "까닭", "누가", "자세히"], detail)


# ---- 대화

def talks():
    """대화 기억 실험의 세는 코드. 이름이 같은 다른 파일과 섞이지 않게 자리를 적어 부른다."""
    spec = importlib.util.spec_from_file_location("memory_measure", ROOT / "experiments/memory/measure.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def as_talk_rows(t, dialogues, rows):
    """남긴 차례를 대화 기억 실험의 report가 읽는 모양으로 바꾼다. 세는 코드는 대화 기억 실험의 것 그대로다."""
    done, out = {(r["id"], r["turn"]): r for r in rows}, []
    for d in dialogues:
        before = None
        for n, (turn, part) in enumerate(zip(d["turns"], t.parts_of(d)), 1):
            r = done.get((d["id"], n))
            if r is None or "error" in r:
                out += [r] if r else []
                break
            out.append({**r, "question": r["read_as"], "size": t.size(r["state"]), "raw_in_state": turn["user"] in json.dumps(r["state"], ensure_ascii=False), "tokens": [sum(c[k] for c in r["calls"]) for k in ("input_tokens", "output_tokens")],
                        "calls": len(r["calls"]), "heard": {"retried": False, **r["heard"]}, "resumed": before and before["intent"] == r["intent"] and set(before["asked"]) <= set(r["asked"]), **t.grade_state(turn, part, r["state"])})
            before = r
    return out


def dialogue_part(dialogues, rows, judged, numbers):
    print("## 5. 이어지는 대화\n")
    turns, whole = {(i["id"], i["turn"]): i for i in turns_as_items(dialogues)}, [d for d in dialogues if over(d, rows)]
    if len(whole) < len(dialogues):
        print(f"**아직 {len(whole)}/{len(dialogues)}개만 끝까지 돌았다. 끝난 대화만 세며, 5개의 수가 아니다.**\n")
    if not whole:
        return print("`NOT_RUN`이다.\n")
    t, keep = talks(), {d["id"] for d in whole}
    parts, seen = {(d["id"], n): p for d in whole for n, p in enumerate(t.parts_of(d), 1)}, {(r["id"], r["turn"]) for r in rows if "error" not in r}
    lost = [k for k in parts if k not in seen]                        # 답이 나오지 않은 차례와 그 뒤의 차례. rules.md 3절대로 그 칸도 모두 틀림이다
    if lost:
        print(f"**{len(lost)}/{len(parts)}차례를 돌지 못했다: {', '.join(f'{i}/{n}' for i, n in lost)}.** 답이 나오지 않은 차례와 그 뒤의 차례다. 아래 표의 앞 네 줄에서는 그 차례의 칸도 분모에 넣어 틀림으로 센다. 나머지 줄은 돈 차례만의 수다.\n")
    numbers["talk.lost"] = len(lost)
    names = sorted({m for d in whole for x in d["turns"] for m in x["missing"]})
    new = {m: item_of(m) for m in names if m not in t.MISSING}
    t.MISSING.update({m: item for m, item in new.items() if item})
    out = as_talk_rows(t, whole, [r for r in rows if r["id"] in keep])
    total = lambda name: [sum(r[name][n] for r in out if "error" not in r) for n in (0, 1)]
    lines = []
    for name, label, need in (("carried", "앞에 말한 조건을 뒤에서 씀", 0.95), ("changed", "바꾼 조건", 1.0), ("drop", "화제를 바꿈: 버릴 것", 1.0), ("stay", "화제를 바꿈: 남길 것", 1.0)):
        k, n = total(name)
        n += sum(len(parts[key][name]) for key in lost)
        numbers[f"talk.{name}"] = [k, n]
        lines.append([label, share(k, n), f"{need:.0%}", "" if not n else "채움" if k / n >= need else "**못 미침**"])
    pairs = {(d["id"], n): x for d in whole for n, x in enumerate(d["turns"], 1)}
    ok = [r for r in out if "error" not in r]
    repeats = [f"{r['id']}/{r['turn']}" for r in ok if t.repeats(pairs[r["id"], r["turn"]], r)]
    mixed = sum(r["mixed"] for r in ok)
    numbers |= {"talk.mixed": mixed, "talk.repeats": repeats, "talk.size": max((r["size"] for r in ok), default=0), "talk.turns": [len(ok), len(pairs)]}
    lines += [["가족의 값이 섞임", mixed, "0", "채움" if not mixed else "**못 미침**"], ["이미 말한 것을 또 물음(코드)", f"{len(repeats)} {', '.join(repeats)}", "0", "채움" if not repeats else "**못 미침**"], ["상태의 가장 큰 크기(바이트)", numbers["talk.size"], "2,048 이하", "채움" if numbers["talk.size"] <= t.LIMIT else "**못 미침**"]]
    table(["재는 것(기준은 대화 기억 실험의 rules.md 8절)", "수", "기준", "견줌"], lines)
    if rest := [f"{i}/{n}" for i, n in parts if (i, n) in seen and ("ours", i, n) not in judged]:
        print(f"**채점하지 않은 차례가 {len(rest)}개 있다({', '.join(rest)}). 답의 맞음의 표를 내지 않는다.**\n")
    else:
        right = lambda k: judged.get(("ours", *k), {}).get("correct", False)          # 돌지 못한 차례는 틀림이다
        lines = [[label, share(sum(map(right, some)), len(some)), span(sum(map(right, some)), len(some))] for label, some in
                 [("답함", [k for k in pairs if turns[k]["group"] == "A"]), ("되물음", [k for k in pairs if turns[k]["group"] == "C"]), ("없다고 함", [k for k in pairs if turns[k]["group"] == "D"]), ("모두", list(pairs))]]
        numbers["talk.right"] = [sum(map(right, pairs)), len(pairs)]
        numbers["talk.asks_again"] = sum(judged.get(("ours", *k), {}).get("asks_again", False) for k in pairs)
        table(["정답의 할 일", "답이 맞음", "95% 구간"], lines)
        table(["대화", "맞은 차례"], [[d["id"], " ".join("맞음" if right((d["id"], n)) else "틀림" for n in range(1, len(d["turns"]) + 1))] for d in whole])
        print(f"채점자가 또 물었다고 본 차례 {numbers['talk.asks_again']}. 한 대화의 차례는 서로 얽혀 있어 구간은 실제보다 좁다.\n")
    spent = times([r for r in rows if r["id"] in keep])          # out의 calls는 대화 기억 실험의 모양(부른 수)이다
    table(["응답 시간(초)", "차례", "중앙값", "95%", "최대"], [[name, n, f"{a:.1f}", f"{b:.1f}", f"{c:.1f}"] for name, (n, a, b, c, _) in spent.items()])
    print(f"되물을 것의 이름 가운데 대화 기억 실험의 표에 없던 것: {', '.join(f'`{m}` → {item or chr(42) * 2 + '모름(채점자의 판정으로 본다)' + chr(42) * 2}' for m, item in new.items()) or '없음'}\n\n<details><summary>대화 기억 실험의 도구가 낸 표 그대로</summary>\n")
    if ok:
        t.report(whole, out)
    print("\n</details>\n")


# ---- 모두

def show(place, judged_files, gold, numbers):
    items, dialogues = {i["id"]: i for i in open_items(gold or place.questions)}, open_items(place.dialogues)
    rows = {m: {r["id"]: r for r in read(place.out / name) if r["id"] in items} for m, name in (("ours", OURS), ("simple", PLAIN))}
    turns, calls = read(place.out / TURNS), read(place.out / CALLS)
    found = {}
    for name in judged_files:
        found |= {(j["kind"], j["method"], j["id"], j["turn"]): j for j in read(place.out / name)}
    judged = {(m, i): j for (kind, m, i, _), j in found.items() if kind == "문항"}
    judged_turns = {(m, i, n): j for (kind, m, i, n), j in found.items() if kind == "대화"}
    causes = {(c["method"], c["id"]): c for c in read(place.out / "causes.jsonl") if c["kind"] == "문항" and c.get("cause")}          # 비워 둔 것은 코드의 어림으로 본다
    if odd := [f"{i}({m}) `{c['cause']}`" for (m, i), c in causes.items() if c["cause"] not in CAUSES]:
        raise SystemExit(f"멈춘다: causes.jsonl에 정하지 않은 까닭이 있다: {', '.join(odd)}. 쓸 수 있는 것: {', '.join(CAUSES)}")
    print("# 최종 평가의 수\n\n`report.py`가 센 것이다. 손으로 고치지 않는다.\n")
    if not place.final:
        print("**해 본 것이다. 개발 문항이고, 답과 판정에 지어낸 것이 섞여 있다. 성능이 아니다.**\n")
    path, runs = place.out / FROZEN, read(place.out / RUNS)
    if path.exists():
        f = json.loads(path.read_text(encoding="utf-8"))
        print(f"고정한 코드 `{f['code_commit'][:10]}`, 기준일 {f['as_of']}, 모델 `{f['settings']['답하는 모델']}`, 강도 {f['calls']['답']['effort']}.")
        for fix in f.get("tool_fixes", []):
            print(f"\n**문항을 연 뒤에 도구를 고쳤다**({fix['at'][:16]}, `{fix['commit']}`, {', '.join(fix['changed'])}): {fix['why']}. 그때까지 받은 것 {fix['answers_then']}")
        if caps := sorted({r["cap"] for r in runs if r.get("cap") not in (None, f["cap"])}):
            print(f"\n**토큰 한도를 고정한 값({f['cap']:,})과 다르게 준 적이 있다: {', '.join(f'{c:,}' for c in caps)}.**")
    if place.final and (off := frozen_problems(place.out) + sealed_problems()):
        print("\n**고정한 것과 다르다.** README에 무엇을 왜 고쳤는지 적는다.\n" + "\n".join(f"- {x}" for x in off))
    if gold:
        print(f"\n**사람이 고친 정답({Path(gold).name})으로 다시 채점한 것이다. 답은 새로 받지 않았다.** 처음 수는 report.md에 있다.")
    other, fails, detours = read(place.out / OTHER), read(place.out / FAILS), [c for c in calls if c.get("detour")]
    print(f"\n응답한 모델: {dict(Counter(c['model'] for c in calls))}. 버린 다른 모델의 답 {len(other)}개({tokens(other):,}토큰). 저장된 다른 모델의 답을 돌아서 받은 것 {len(detours)}개. 끊긴 부름 {len(fails)}번 {dict(Counter(x['error'] for x in fails)) or ''}. 돌린 횟수 {dict(Counter(r['what'] for r in runs))}, 도중에 멈춰 이어 받은 것 {', '.join(sorted({s for r in runs for s, why in r['stopped'].items() if not why.startswith('시작하지 않음')})) or '없음'}.")
    print(f"\n쓴 토큰: " + ", ".join(f"{s} {tokens(c for c in calls if c['stage'] == s):,}" for s in STAGES) + f". 모두 {tokens(calls) + tokens(other):,}\n")
    print(f"문항: 우리 방법 {len(rows['ours'])}/{len(items)}, 단순한 RAG {len(rows['simple'])}/{len(items)}. 대화 {sum(over(d, turns) for d in dialogues)}/{len(dialogues)}. 문항과 정답은 AI가 확인했고 사람의 확인은 `NOT_RUN`이다.\n")
    if (missing := [i for i in items if i not in rows["ours"]]) and place.final:
        return print(f"**아직 끝나지 않았다({len(missing)}문항 남음). 끝난 것만으로 성능을 말하지 않으므로 표를 내지 않는다.**")
    if place.final is False:                                          # 해 볼 때는 있는 문항만 센다
        items = {i: items[i] for i in items if i in rows["ours"]}
        rows["simple"] = {i: r for i, r in rows["simple"].items() if i in items}
    need = [(m, i) for m in rows for i, r in rows[m].items() if "error" not in r and (m, i) not in judged]
    if need:
        return print(f"**채점하지 않은 답이 {len(need)}개 있다. 맞음의 표를 내지 않는다.**")
    for name in (n.replace("judged", "judges").replace(".jsonl", ".json") for n in judged_files):
        if (place.out / name).exists():
            j = json.loads((place.out / name).read_text(encoding="utf-8"))
            numbers["judges"] = j
            print(f"채점(`{name}`): 답 {j['answers']}개를 만들지 않은 AI 둘이 방법을 가리고 따로 채점했다. 섞은 틀린 답 {j['planted_counted']}개에서 찾은 것 {j['planted_found']}. 갈린 답 {j['split']}개(맞음이 갈린 것 {j['split_correct']}개), 셋째 {'가 가림' if j['third'] else '없음(갈린 것은 틀림)'}. 방법을 거의 알 수 있는 채점이다([rules.md 7절](rules.md#7-채점)). 사람의 확인은 `NOT_RUN`이다." + "".join(f" **섞은 틀린 답을 많이 놓쳐 버린 판정이 있다: {', '.join(x['redo'])}번 채점자, {x['planted_counted']}개에서 찾은 것 {x['planted_found']}.**" for x in j.get("discarded", [])))
    print()
    catalog = Catalog(as_of=AS_OF)
    questions(items, rows, judged, catalog, numbers)
    why_wrong(items, {m: r for m, r in rows.items() if r}, judged, causes, numbers)
    dialogue_part(dialogues, turns, judged_turns, numbers)
    print("## 6. 문항마다\n")
    mark = lambda m, i: "" if i not in rows[m] else "멈춤" if "error" in rows[m][i] else "맞음" if judged[m, i]["correct"] else "틀림"
    table(["문항", "묶음", "단순한 RAG", "우리 방법", "한 일", "근거가 넘어감", "답에 빠진 값", "초", "다시 찾음"], [[i, items[i]["group"], mark("simple", i), mark("ours", i), f"{r.get('action', '')} {', '.join(r.get('ask') or [])}", f"{sum(r.get('reached') or [])}/{len(r.get('reached') or [])}",
           ", ".join(values_lost(items[i], r.get("text", "")))[:60], r["seconds"], "씀" if (r.get("retry") or {}).get("taken") else "처음 답을 씀" if r.get("retry") else ""] for i in items for r in [rows["ours"][i]]])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--judged", nargs="+", default=["judged.jsonl"])
    parser.add_argument("--gold", type=Path)
    parser.add_argument("--tag", default="")
    parser.add_argument("--practice", metavar="폴더")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    place, numbers, text = place_of(args.practice), {}, io.StringIO()
    with contextlib.redirect_stdout(text):
        show(place, args.judged, args.gold, numbers)
    print(text.getvalue())
    (place.out / f"report{args.tag}.md").write_text(text.getvalue(), encoding="utf-8", newline="\n")
    (place.out / f"numbers{args.tag}.json").write_text(json.dumps(numbers, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return numbers


if __name__ == "__main__":
    main()
