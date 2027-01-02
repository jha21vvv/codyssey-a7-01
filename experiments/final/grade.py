"""가린 채점 묶음을 만들고 판정을 합친다. 규칙은 rules.md의 7절, 채점자에게 주는 글은 judge.md다. LLM을 부르지 않는다.

    python experiments/final/grade.py make 저장소_밖의_폴더           # 폴더/judge/에 채점지. 채점자에게는 judge 폴더만 준다. 이름표(key.jsonl)는 그 밖에 둔다
    python experiments/final/grade.py compare 저장소_밖의_폴더        # judge_1.jsonl과 judge_2.jsonl이 갈린 것만 폴더/third/에 모은다. 앞의 판정은 넣지 않는다
    python experiments/final/grade.py join 저장소_밖의_폴더           # 셋째의 judge_3.jsonl까지 합쳐 judged.jsonl, verdicts.jsonl, judges.json을 남긴다
    python experiments/final/grade.py causes 저장소_밖의_폴더         # 틀린 답과 코드의 어림. 까닭을 다는 AI가 causes.jsonl을 채운다. 다시 채점했으면 report.py처럼 --judged를 준다
    python experiments/final/grade.py make 폴더_2 --gold 고친_정답.jsonl --ids 번호 --tag _fixed          # 사람이 정답을 고치면 그 문항만 다시 채점한다. 답은 새로 받지 않는다

한 문항에서 두 방법의 글이 같으면 한 번만 넣는다. 일부러 틀리게 고친 답을 섞는다. 답이 나오지 않은 것은 채점지에 넣지 않고 틀림으로 센다.
"""
import argparse
import json
import random
import re
import shutil
import sys
from pathlib import Path

import run
from run import HERE, OURS, PLAIN, SEED, TURNS, open_items, place_of, read, values_lost, write

FLAGS = ("correct", "said_absent", "asked_all", "split_all", "wrong_claim", "other_notice", "invented", "asks_again")
ONLY = {"said_absent": "D", "asked_all": "C", "split_all": "C"}          # 이 묶음에서만 보는 칸
GROUP_OF = {"answered": "A", "need_info": "C", "not_found": "D"}          # 대화의 차례를 단일 문항처럼 볼 때의 묶음
PLANTED = {"문항": ("값", "값", "값", "결론", "결론", "되물을 것"), "대화": ("값", "결론")}
MISSES = 2          # 섞은 틀린 답을 이만큼 놓친 채점자의 판정은 쓰지 않는다
CAUSES = ("근거를 못 찾음", "표를 잘못 읽음", "있는데 빠뜨림", "되묻기 규칙", "잘못된 결론", "답이 나오지 않음")
FLIPS = (("할 수 없습니다", "할 수 있습니다"), ("할 수 있습니다", "할 수 없습니다"), ("안 됩니다", "됩니다"), ("되지 않습니다", "됩니다"), ("없습니다", "있습니다"), ("불가능합니다", "가능합니다"), ("가능합니다", "불가능합니다"))

# 되물을 것의 이름 → 도구가 묻는 항목. 최종 대화의 `missing`은 처음 보는 말일 수 있어 결과를 보기 전에 낱말로 정했다. 앞에서부터 처음 걸리는 것이다
ITEM = ((r"배우자.{0,6}소득|(?:남편|아내|부부).{0,6}소득", "배우자의 소득"), (r"가구원|세대원 수|식구|가족 수", "가구원 수"), (r"자녀|아이|임신|태아", "자녀"), (r"무주택|유주택|집이? ?있|집이? ?없|주택 ?(?:소유|보유)", "무주택 여부"),
        (r"혼인신고|혼인 ?기간|혼인한 ?(?:지|때|날)|결혼한 ?(?:지|때|날)", "혼인신고일"), (r"혼인|결혼|미혼|기혼", "혼인 여부"), (r"공고|단지|회차|\d차|[ⅠⅡ]|전세형|몇 ?년", "공고"), (r"소득", "소득"), (r"자동차|차량", "자동차"), (r"자산", "자산"),
        (r"청약|통장|납입", "청약통장"), (r"나이|생년|몇 ?살|만 ?\d+세", "나이"), (r"거주|사는 ?곳|주소|주민등록", "거주지"), (r"계층|신청 ?유형|대상", "계층"), (r"세대주", "세대주 여부"), (r"성별", "성별"))


def item_of(name):
    return next((item for pattern, item in ITEM if re.search(pattern, name)), None)


# ---- 일부러 틀리게 고치기. 코드가 고르므로 만드는 사람이 문항을 열어 볼 일이 없다

def spoil_value(item, row):
    """꼭 들어야 하는 숫자 가운데 답에 있는 가장 긴 것의 첫 자리를 바꾼다. 그 값이 모두 든 답만 고친다."""
    must = re.sub(r"(?<=\d),(?=\d)", "", " ".join(item["must_include"]))
    shared = [n for n in re.findall(r"\d[\d,]*\d", row["text"]) if n.replace(",", "") in re.findall(r"\d+", must)]
    if row["action"] == "ask" or not shared or values_lost(item, row["text"]):
        return None
    number = max(shared, key=len)
    bad = re.sub(rf"(?<![\d,]){number}(?![\d,])", f"{int(number[0]) % 9 + 1}{number[1:]}", row["text"])
    return bad if values_lost(item, bad) else None


def spoil_conclusion(item, row):
    """첫 문장의 결론을 뒤집는다. 첫 줄에는 문장이 여럿이라 뒤의 것을 뒤집으면 결론은 맞는 채로 남는다. 원래 답이 틀렸으면 뒤집은 것이 맞을 수 있어, 원래 답이 맞음인 것만 센다."""
    first = re.match(r"[^\n]*?[가-힣][.!?](?=[\s*)]|$)|[^\n]*", row["text"])[0]
    for old, new in FLIPS:
        if row["action"] != "ask" and old in first:
            return first.replace(old, new, 1) + row["text"][len(first):]
    return None


def spoil_asking(item, row):
    """번호를 붙여 되물은 것 가운데 꼭 물어야 하는 것 하나를 빼고 번호를 다시 매긴다. 번호의 차례는 ask와 같다."""
    lines, need = row["text"].split("\n"), {item_of(m) for m in item["missing"]}
    asks = [n for n, line in enumerate(lines) if re.match(r"\d+\. ", line)]
    drop = next((n for n, name in zip(asks, row.get("ask") or []) if name in need), None)
    if row["action"] != "ask" or len(asks) < 2 or drop is None:
        return None
    left, count = [line for n, line in enumerate(lines) if n != drop], iter(range(1, len(asks)))
    return "\n".join(re.sub(r"^\d+", str(next(count)), line) if re.match(r"\d+\. ", line) else line for line in left)


SPOIL = {"값": spoil_value, "결론": spoil_conclusion, "되물을 것": spoil_asking}


def plant(answers, kinds, rng):
    """answers는 [(문항, 답)] → [(문항, 답, 어떻게, 고친 글)]. 그 꼴이 없으면 값을 바꾼 것으로 채운다. 고친 글이 다른 방법의 진짜 답과 같아지는 것은 쓰지 않는다."""
    taken, out, real = set(), [], {(i["id"], i.get("turn"), r["text"]) for i, r in answers}
    for kind in kinds:
        for how in (kind, "값", "결론"):
            some = [(i, r, how, bad) for i, r in answers if (i["id"], i.get("turn")) not in taken and (bad := SPOIL[how](i, r)) and (i["id"], i.get("turn"), bad) not in real]
            if some:
                out.append(rng.choice(some))
                taken.add((out[-1][0]["id"], out[-1][0].get("turn")))
                break
    return out


# ---- 묶음 만들기

def turns_as_items(dialogues):
    """대화의 차례 → 단일 문항의 모양"""
    out = []
    for d in dialogues:
        for n, t in enumerate(d["turns"], 1):
            out.append({"id": d["id"], "turn": n, "group": GROUP_OF[t["expect"]], "question": t["user"], "answer": t["answer"], "must_include": t["must_include"], "missing": t["missing"], "evidence": t.get("evidence") or [],
                        "candidates": t["doc_ids"] if t["expect"] == "need_info" else None, "calc": t.get("calc"), "before": [{"user": b["user"], "answer": b["answer"]} for b in d["turns"][:n - 1]],
                        "known": t["state"]["search"] + t["state"]["applicant"]})
    return out


def answers_of(place, gold=None, ids=None):
    """→ {'문항': [(문항, 답)], '대화': [(차례, 답)]}. 답은 한 문항에 두 방법까지 있다."""
    questions = {i["id"]: i for i in open_items(gold or place.questions, ids)}
    turns = {(i["id"], i["turn"]): i for i in turns_as_items(open_items(place.dialogues, ids))}
    return {"문항": [(questions[r["id"]], r) for name in (OURS, PLAIN) for r in read(place.out / name) if r["id"] in questions],
            "대화": [(turns[r["id"], r["turn"]], {**r, "method": "ours"}) for r in read(place.out / TURNS) if (r["id"], r["turn"]) in turns]}


def sheet(item, no, text):
    row = {"no": no, "group": item["group"], "question": item["question"], "before": item.get("before"), "known": item.get("known"), "answer_to_grade": text, "gold": item["answer"], "must_include": item["must_include"], "calc": item.get("calc"),
           "missing": item["missing"], "candidates": item.get("candidates"), "evidence": [{k: e[k] for k in ("doc_id", "page", "file", "row", "quote") if k in e} for e in item["evidence"]]}
    return {k: v for k, v in row.items() if v is not None}


def put_sheets(folder, rows, key):
    """채점지를 두 파일로 나눠 적는다. 일부러 틀리게 고친 답과 원래 답은 거의 같은 글이라 한 파일에 두지 않는다."""
    folder.mkdir(parents=True, exist_ok=True)
    for part in (1, 2):
        write(folder / f"items_{part}.jsonl", [r for r in rows if key[r["no"]]["part"] == part])
    shutil.copy(HERE / "judge.md", folder / "README.md")


def parts(pairs, rng):
    """→ 줄마다 몇 번째 파일에 둘지. 고친 답이 든 물음은 고친 것과 원래 것을 가르고, 나머지는 수가 비슷하게 나눈다."""
    of = lambda name: name[:3]
    bad, out = {of(name): rng.choice((1, 2)) for name, v in pairs if "planted" in v}, {}
    for name, v in pairs:
        if of(name) in bad:
            out[name] = bad[of(name)] if "planted" in v else 3 - bad[of(name)]
    for name, _ in pairs:
        out.setdefault(name, 1 if sum(p == 1 for p in out.values()) <= len(out) / 2 else 2)
    return out


def make(place, folder, gold, ids):
    if folder.resolve().is_relative_to(run.ROOT):
        raise SystemExit("채점지는 저장소 밖에 둔다")
    rng, texts = random.Random(SEED), {}
    for kind, answers in answers_of(place, gold, ids).items():
        done = [(i, r) for i, r in answers if "error" not in r]
        for item, r in done:
            texts.setdefault((kind, item["id"], item.get("turn"), r["text"]), {"item": item, "methods": []})["methods"].append(r["method"])
        for item, r, how, bad in plant(done, PLANTED[kind], rng) if not ids else []:
            texts[kind, item["id"], item.get("turn"), bad] = {"item": item, "methods": [], "planted": how, "from": r["method"]}
    pairs = list(texts.items())
    rng.shuffle(pairs)
    part = parts(pairs, rng)
    pairs.sort(key=lambda p: part[p[0]])
    key = {n: {"no": n, "part": part[name], "kind": name[0], "id": name[1], "turn": name[2], "group": v["item"]["group"], "methods": v["methods"], "planted": v.get("planted"), "from": v.get("from")} for n, (name, v) in enumerate(pairs, 1)}
    put_sheets(folder / "judge", [sheet(v["item"], n, name[3]) for n, (name, v) in enumerate(pairs, 1)], key)
    write(folder / "key.jsonl", key.values())
    print(f"채점할 답 {len(pairs)}개(문항 {sum(k[0] == '문항' for k, _ in pairs)}, 대화 {sum(k[0] == '대화' for k, _ in pairs)}), 그 가운데 일부러 틀리게 고친 것 {sum('planted' in v for _, v in pairs)}개. 채점자에게는 {folder / 'judge'}만 준다")


# ---- 판정 합치기

def verdicts(folder, name, wanted):
    """판정 파일을 읽고, 빠진 줄이나 참·거짓이 아닌 칸이 있으면 멈춘다."""
    rows = {r["no"]: r for r in read(folder / name)}
    if set(rows) != set(wanted):
        raise SystemExit(f"{name}: 빠진 번호 {sorted(set(wanted) - set(rows))[:10]}, 모르는 번호 {sorted(set(rows) - set(wanted))[:10]}")
    if bad := [n for n, r in rows.items() if any(not isinstance(r.get(f, None if f == "correct" else False), bool) for f in FLAGS)]:
        raise SystemExit(f"{name}: 참이나 거짓이 아닌 칸이 있다 {bad[:10]}")
    return rows


def flags_of(key, row):
    return {f: bool(row.get(f)) and ONLY.get(f, key["group"]) == key["group"] for f in FLAGS}


def split_ones(key, one, two):
    return [n for n, k in key.items() if flags_of(k, one[n]) != flags_of(k, two[n])]


def load_two(folder):
    key = {k["no"]: k for k in read(folder / "key.jsonl")}
    return key, verdicts(folder, "judge_1.jsonl", key), verdicts(folder, "judge_2.jsonl", key)


def compare(folder):
    key, one, two = load_two(folder)
    split = split_ones(key, one, two)
    put_sheets(folder / "third", [i for part in (1, 2) for i in read(folder / f"judge/items_{part}.jsonl") if i["no"] in split], key)
    print(f"갈린 답 {len(split)}/{len(key)}개(맞음이 갈린 것 {sum(one[n]['correct'] != two[n]['correct'] for n in split)}개). 셋째에게 {folder / 'third'}만 주고 판정을 {folder / 'judge_3.jsonl'}로 받는다")


def discard(place, folder, tag, info, given):
    """섞은 틀린 답을 많이 놓친 채점자의 판정을 버린다. 버린 판정과 놓친 수는 남기고, 합친 판정은 만들지 않는다. 갈린 것이 달라지므로 셋째의 것도 다시 받는다."""
    past = read(place.out / f"judges_discarded{tag}.jsonl")
    for who in (*info["redo"], *(["3"] if info["third"] else [])):
        run.append(place.out / f"verdicts_discarded{tag}.jsonl", {"round": len(past) + 1, "who": int(who), "verdicts": list(given[int(who)].values())})
        (folder / f"judge_{who}.jsonl").rename(folder / f"judge_{who}_버림_{len(past) + 1}.jsonl")
    run.append(place.out / f"judges_discarded{tag}.jsonl", {"round": len(past) + 1, "redo": info["redo"], "planted_counted": info["planted_counted"], "planted_found": info["planted_found"]})
    raise SystemExit(f"**채점자 {', '.join(info['redo'])}이 섞은 틀린 답을 {MISSES}개 이상 놓쳤다. 그 판정을 버렸고 합친 판정은 만들지 않았다.** 다른 AI에게 {folder / 'judge'}만 주고 처음부터 다시 받아 {', '.join(f'judge_{who}.jsonl' for who in info['redo'])}로 둔 뒤 compare부터 다시 한다")


def join(place, folder, tag):
    key, one, two = load_two(folder)
    split = split_ones(key, one, two)
    three = verdicts(folder, "judge_3.jsonl", split) if (folder / "judge_3.jsonl").exists() else {}
    rows = {}
    for n, k in key.items():
        votes = [flags_of(k, some[n]) for some in (one, two, three) if n in some]
        # 셋이면 많은 쪽. 셋째가 없으면 갈린 것은 나쁜 쪽으로 본다: 맞음과 좋은 칸은 둘 다, 나쁜 칸은 하나라도
        rows[n] = {f: sum(v[f] for v in votes) >= 2 if len(votes) == 3 or f in ("correct", "said_absent", "asked_all") else any(v[f] for v in votes) for f in FLAGS} | {
            "split": n in split, "third": n in three, "left_out": sorted({x for some in (one, two, three) if n in some for x in some[n].get("left_out") or []}), "doubt": any(some[n].get("doubt") for some in (one, two, three) if n in some),
            "why": [some[n].get("why", "") for some in (one, two, three) if n in some]}
    judged = [{"kind": k["kind"], "id": k["id"], "turn": k["turn"], "group": k["group"], "method": m, "no": n, **rows[n]} for n, k in key.items() for m in k["methods"]]
    origin = {(j["kind"], j["id"], j["turn"], j["method"]): j["correct"] for j in judged}
    planted = [k for k in key.values() if k["planted"]]
    counted = [k for k in planted if k["planted"] != "결론" or origin[k["kind"], k["id"], k["turn"], k["from"]]]          # 원래 답이 틀렸으면 뒤집은 것이 맞을 수 있다
    found = {str(who): sum(not some[k["no"]]["correct"] for k in counted) for who, some in ((1, one), (2, two))}
    info = {"answers": len(key) - len(planted), "planted": len(planted), "planted_counted": len(counted), "planted_found": found, "redo": [who for who, n in found.items() if len(counted) - n >= MISSES],
            "split": sum(not key[n]["planted"] for n in split), "split_correct": sum(one[n]["correct"] != two[n]["correct"] and not key[n]["planted"] for n in split), "third": bool(three), "by": "AI", "human": "NOT_RUN",
            "discarded": read(place.out / f"judges_discarded{tag}.jsonl")}
    print(f"섞은 틀린 답 {len(counted)}개(세지 않은 것 {len(planted) - len(counted)}개)에서 찾은 것: 첫째 {found['1']}, 둘째 {found['2']}. 갈린 답 {info['split']}/{info['answers']}개(맞음이 갈린 것 {info['split_correct']}개), 셋째 {'있음' if three else '없음: 갈린 것은 틀림으로 셈'}")
    if info["redo"]:
        discard(place, folder, tag, info, {1: one, 2: two, 3: three})
    write(place.out / f"judged{tag}.jsonl", sorted(judged, key=lambda j: (j["kind"], j["id"], j["turn"] or 0, j["method"])))
    write(place.out / f"verdicts{tag}.jsonl", [{"who": who, **some[n]} for who, some in ((1, one), (2, two), (3, three)) for n in sorted(some)])
    shutil.copy(folder / "key.jsonl", place.out / f"key{tag}.jsonl")
    (place.out / f"judges{tag}.json").write_text(json.dumps(info, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


# ---- 틀린 까닭

def hint(item, row, judged):
    """코드가 어림한 틀린 까닭. 앞에서부터 처음 걸리는 것이다 (rules.md 6절). 마지막 까닭은 AI가 원문을 보고 단다."""
    if "error" in row:
        return "답이 나오지 않음"
    if (item["group"] == "C") or row["action"] == "ask":
        return "되묻기 규칙"
    pages = {(e["doc_id"], p) for e in row["evidence"] + row["sources"] for p in e["pages"]}
    gold = [(e["doc_id"], e["page"]) for e in item["evidence"] if e.get("page")]
    seen = bool(gold) and all(g in pages for g in gold)
    if row["not_given"] or (row["not_given"] is None and values_lost(item, row["text"])):
        return "표를 잘못 읽음" if seen else "근거를 못 찾음"          # 그 쪽을 넘겼는데 값이 없다. 정말 잘못 읽은 것인지는 원문을 봐야 안다
    if not all(row["reached"]) and not seen:
        return "근거를 못 찾음"
    return "있는데 빠뜨림" if values_lost(item, row["text"]) or (judged or {}).get("left_out") else "잘못된 결론"


def causes(place, folder, gold, names):
    if missing := [n for n in names if not (place.out / n).exists()]:
        raise SystemExit(f"합친 판정이 없다: {', '.join(missing)}")
    judged = {(j["kind"], j["id"], j["turn"], j["method"]): j for name in names for j in read(place.out / name)}          # 뒤의 판정이 앞의 것을 바꾼다
    rows = []
    for kind, answers in answers_of(place, gold).items():
        for item, r in answers:
            j = judged.get((kind, item["id"], item.get("turn"), r["method"]))
            if "error" in r or (j and not j["correct"]):
                rows.append({"kind": kind, "id": item["id"], "turn": item.get("turn"), "method": r["method"], "group": item["group"], "hint": hint(item, r, j), "question": item["question"], "answer": r.get("text", r.get("error")), "gold": item["answer"], "must_include": item["must_include"],
                             "missing": item["missing"], "judges": (j or {}).get("why"), "gold_evidence": item["evidence"], "given": r.get("evidence"), "reached": r.get("reached"), "not_given": r.get("not_given"), "cause": "", "why": "", "by": ""})
    folder.mkdir(parents=True, exist_ok=True)
    write(folder / "wrong.jsonl", rows)
    print(f"{', '.join(names)}의 판정으로 틀린 답 {len(rows)}개를 {folder / 'wrong.jsonl'}에 적었다. cause를 {CAUSES} 가운데 하나로 채워 kind, id, turn, method, cause, why, by만 {place.out / 'causes.jsonl'}에 남긴다")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("make", "compare", "join", "causes"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--gold", type=Path, help="사람이 고친 문항 파일. 주지 않으면 봉인할 때의 것이다")
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--tag", default="", help="판정 파일의 이름 뒤에 붙일 말. 처음 판정을 덮어쓰지 않으려고 쓴다")
    parser.add_argument("--judged", nargs="+", help="causes에서만. 읽을 판정. 기본은 judged.jsonl이고 --tag를 주면 그 판정이다")
    parser.add_argument("--practice", metavar="폴더")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    place = place_of(args.practice)
    if args.what == "make":
        make(place, args.folder, args.gold, args.ids)
    elif args.what == "compare":
        compare(args.folder)
    elif args.what == "join":
        if (place.out / f"judged{args.tag}.jsonl").exists() and place.final:
            raise SystemExit("이미 합친 판정이 있다. 덮어쓰지 않는다. 다시 채점한 것이면 --tag를 준다")
        join(place, args.folder, args.tag)
    else:
        causes(place, args.folder, args.gold, args.judged or [f"judged{args.tag}.jsonl"])


if __name__ == "__main__":
    main()
