"""답을 가리고 읽은 것과 정답을 견준다 (D-024). 절차는 question_rules.md의 5절에 있다. LLM을 부르지 않는다.

python eval/blind_check.py sheet   문항.jsonl 읽을것.jsonl [--ids dev-21 dev-22]      # 질문과 공고 번호만 남긴다
python eval/blind_check.py plant   문항.jsonl 틀린답.jsonl 바꾼문항.jsonl 열쇠.json --count 6
python eval/blind_check.py compare 바꾼문항.jsonl 읽은것.jsonl 가릴것.jsonl 열쇠.json     # 갈린 것과 글로 견줄 것만 이름 없이 내보낸다
python eval/blind_check.py settle  바꾼문항.jsonl 읽은것.jsonl 판정.jsonl 열쇠.json [--list]
python eval/blind_check.py absent  문항.jsonl 없는말.jsonl                         # D의 낱말이 공고 전체에서 나온 곳

읽은 것의 한 줄: {"id", "status", "answer", "values": [...], "pages": [{"doc_id", "page"} 또는 {"doc_id", "file", "row"}], "ambiguous": 까닭 또는 ""}
대화는 차례마다 한 줄이고 번호가 `dlg-01#2`이다. 판정의 한 줄: {"id", "verdict": "가"|"나"|"둘 다 맞음"|"둘 다 틀림"|"애매함", "why"}
화면에는 수만 찍는다. 최종 문항을 나눠 준 쪽이 내용을 보지 않게 하려는 것이다. --list를 줄 때만 번호와 까닭을 찍는다.
"""

import argparse
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from check_questions import counts_and_times, lost_facts, squeeze  # noqa: E402

from notice_rag.values import amounts, dates, ratios  # noqa: E402

SEED = 20270101
STATUS = {"A": "answered", "B": "answered", "C": "need_info", "D": "not_found"}
VERDICTS = ("가", "나", "둘 다 맞음", "둘 다 틀림", "애매함")
SAME, TEXT, SPLIT = "같음", "글로 견줌", "갈림"
THIN = 200  # 글이 이보다 적은 쪽은 그림일 수 있어 눈으로 본다


def read(path):
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write(path, rows):
    return Path(path).write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
        newline="\n",
    )


def docs_of(item):
    return sorted(
        {e["doc_id"] for e in item["evidence"]}
        | set(item.get("candidates", []))
        | set(item.get("doc_ids", []))
    )


def units(items):
    """견줄 단위로 편다. 단일 문항은 그대로, 대화는 차례마다 하나(`dlg-01#2`)."""
    for item in items:
        for number, turn in enumerate(item.get("turns", []), 1):
            yield {
                **turn,
                "id": f"{item['id']}#{number}",
                "status": turn["expect"],
                "question": " / ".join(t["user"] for t in item["turns"][:number]),
            }
        if "turns" not in item:
            yield {**item, "status": STATUS[item["group"]]}


def sheet(items):
    """읽는 AI에게 줄 것. 정답, 묶음, 쪽을 뺀다."""
    return [
        {
            "id": i["id"],
            **(
                {
                    "turns": [t["user"] for t in i["turns"]],
                    "doc_ids": sorted({d for t in i["turns"] for d in docs_of(t)}),
                }
                if "turns" in i
                else {"question": i["question"], "doc_ids": docs_of(i)}
            ),
        }
        for i in items
    ]


def plant(items, wrong, count, seed=SEED):
    """틀린 답을 count개 섞는다. 네 묶음에서 하나 이상 고르고 나머지는 아무 데서나 고른다. → (바꾼 문항, 바꾼 번호)"""
    rng, wrong = random.Random(seed), {w["id"]: w for w in wrong}
    pool = [i for i in items if i["id"] in wrong]
    picked = [
        rng.choice(group) for g in "ABCD" if (group := [i["id"] for i in pool if i["group"] == g])
    ]
    picked += rng.sample([i["id"] for i in pool if i["id"] not in picked], count - len(picked))
    return [
        {**i, **{k: wrong[i["id"]][k] for k in ("answer", "must_include")}}
        if i["id"] in picked
        else i
        for i in items
    ], sorted(picked)


def has_value(must):
    return bool(
        amounts(must)
        or dates(must)
        or ratios(must)
        or counts_and_times(must)
        or re.search(r"\d{1,3}(?:,\d{3})+", must)
    )


def place(p):
    return (
        (p["doc_id"], p["page"]) if "page" in p else (p["doc_id"], Path(p["file"]).name, p["row"])
    )


def compare(item, reading):
    """→ (판정, [까닭])"""
    if reading is None:
        return SPLIT, ["읽지 않음"]
    why = []
    if reading["status"] != item["status"]:
        why.append(f"상태가 다름: {item['status']} / {reading['status']}")
    if reading.get("ambiguous"):
        why.append("둘로 읽힌다고 함")
    told = [reading["answer"], *map(str, reading.get("values", []))]
    if item["status"] == "answered" and (lost := lost_facts(item["must_include"], told)):
        why.append(f"읽은 답에 없는 값: {', '.join(lost)}")
    if item["status"] == "answered" and not {place(e) for e in item["evidence"]} & {
        place(p) for p in reading["pages"]
    }:
        why.append("근거로 댄 쪽이 겹치지 않음")
    if why:
        return SPLIT, why
    return (
        (SAME, [])
        if item["status"] == "answered" and all(map(has_value, item["must_include"]))
        else (TEXT, [])
    )


def side(answer, must, status, pages):
    return {"status": status, "answer": answer, "values": must, "pages": pages}


def outgoing(items, readings, seed=SEED):
    """가릴 AI에게 줄 것과 열쇠. 어느 쪽이 정답 파일의 것인지는 열쇠에만 있다."""
    rng, by_id, rows, key = random.Random(seed), {r["id"]: r for r in readings}, [], {}
    for item in units(items):
        kind, _ = compare(item, by_id.get(item["id"]))
        if kind == SAME:
            continue
        r = by_id.get(item["id"]) or {"answer": "", "status": "", "pages": []}
        pair = [
            side(
                item["answer"],
                item["must_include"],
                item["status"],
                [{k: v for k, v in e.items() if k != "quote"} for e in item["evidence"]],
            ),
            side(r["answer"], r.get("values", []), r["status"], r["pages"]),
        ]
        flip = rng.random() < 0.5
        key[item["id"]] = "나" if flip else "가"
        rows.append(
            {
                "id": item["id"],
                "question": item["question"],
                "doc_ids": docs_of(item),
                "가": pair[flip],
                "나": pair[not flip],
                "읽은 쪽의 말": r.get("ambiguous", ""),
            }
        )
    return rows, key


def settle(items, readings, verdicts, key, planted):
    """→ [(번호, 결과, 섞은 답인지)]. 결과: 같음, 정답이 맞음, 정답이 틀림, 애매함, 가리지 않음"""
    by_id, judged, out = (
        {r["id"]: r for r in readings},
        {v["id"]: v["verdict"] for v in verdicts},
        [],
    )
    for item in units(items):
        verdict = judged.get(item["id"])
        if compare(item, by_id.get(item["id"]))[0] == SAME:
            result = SAME
        elif verdict not in VERDICTS:
            result = "가리지 않음"
        else:
            result = (
                "애매함"
                if verdict == "애매함"
                else "정답이 맞음"
                if verdict in (key[item["id"]], "둘 다 맞음")
                else "정답이 틀림"
            )
        out.append((item["id"], result, item["id"] in planted))
    return out


def absent(item, files):
    """D의 낱말이 공고 전체에서 나온 곳과, 글이 적어 눈으로 봐야 하는 쪽"""
    out = {"id": item["id"], "question": item["question"], "found": [], "look": []}
    for doc_id in docs_of(item):
        with pymupdf.open(ROOT / "data" / files[doc_id]) as doc:
            for number, page in enumerate(doc, 1):
                text = re.sub(r"[\s\x00-\x1f\xad\u200b-\u200d]+", " ", page.get_text())
                if len(squeeze(text)) < THIN:
                    out["look"].append({"doc_id": doc_id, "page": number})
                # PDF가 낱말 사이를 띄우거나 붙여 놓은 것도 찾는다
                for term in item["absent_terms"]:
                    for m in re.finditer(r"\s?".join(map(re.escape, squeeze(term))), text):
                        out["found"].append(
                            {
                                "doc_id": doc_id,
                                "page": number,
                                "term": term,
                                "text": text[max(0, m.start() - 60) : m.end() + 60],
                            }
                        )
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("what", choices=["sheet", "plant", "compare", "settle", "absent"])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument(
        "--list", action="store_true", help="번호와 까닭도 찍는다. 최종 문항에는 쓰지 않는다"
    )
    args = ap.parse_args(argv)
    items, rest = read(args.paths[0]), args.paths[1:]
    if args.ids:
        items = [i for i in items if i["id"] in args.ids]
    if args.what == "sheet":
        write(rest[0], sheet(items))
        print(f"{len(items)}개")
    elif args.what == "plant":
        changed, picked = plant(items, read(rest[0]), args.count)
        write(rest[1], changed)
        Path(rest[2]).write_text(
            json.dumps({"planted": picked}, ensure_ascii=False), encoding="utf-8"
        )
        print(f"{len(items)}개에 틀린 답 {len(picked)}개를 섞음")
    elif args.what == "compare":
        readings, old = (
            read(rest[0]),
            json.loads(Path(rest[2]).read_text(encoding="utf-8")) if Path(rest[2]).exists() else {},
        )
        rows, key = outgoing(items, readings)
        write(rest[1], rows)
        Path(rest[2]).write_text(
            json.dumps({**old, "side": key}, ensure_ascii=False), encoding="utf-8"
        )
        by_id = {r["id"]: r for r in readings}
        kinds = {i["id"]: compare(i, by_id.get(i["id"])) for i in units(items)}
        print(dict(Counter(k for k, _ in kinds.values())))
        if args.list:
            print(
                "\n".join(
                    f"{i} {k} {'; '.join(why)}" for i, (k, why) in kinds.items() if k == SPLIT
                )
            )
    elif args.what == "settle":
        key = json.loads(Path(rest[2]).read_text(encoding="utf-8"))
        rows = settle(items, read(rest[0]), read(rest[1]), key["side"], set(key.get("planted", [])))
        print("섞지 않은 것", dict(Counter(r for _, r, p in rows if not p)))
        print(
            "섞은 틀린 답",
            dict(
                Counter(
                    "찾음" if r in ("정답이 틀림", "애매함") else "놓침" for _, r, p in rows if p
                )
            ),
        )
        if args.list:
            why = {v["id"]: v.get("why", "") for v in read(rest[1])}
            print(
                "\n".join(
                    f"{i}{' (섞은 답)' if p else ''} {r} {why.get(i, '')}"
                    for i, r, p in rows
                    if r not in (SAME, "정답이 맞음") or p
                )
            )
    else:
        files = {m["doc_id"]: m["file"] for m in read(ROOT / "data/metadata.jsonl")}
        rows = [absent(u, files) for u in units(items) if u["absent_terms"]]
        write(rest[0], rows)
        print(
            f"D {len(rows)}개, 나온 곳 {sum(len(r['found']) for r in rows)}번, 눈으로 볼 쪽 {sum(len(r['look']) for r in rows)}쪽"
        )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
