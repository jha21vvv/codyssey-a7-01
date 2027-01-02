"""공고 50개에서 재기. 세는 규칙은 rules.md에 있다.

    python experiments/notices_50/measure.py conditions --env-file 설정_파일      # 질문에서 조건 뽑기. 조건 뽑기 실험에서 뽑은 40개는 그대로 쓴다
    python experiments/notices_50/measure.py search                              # 다른 공고에서 찾은 수
    python experiments/notices_50/measure.py answers --env-file 설정_파일         # 찾은 근거로 답 받기. 떼어 둔 공고는 넘기지 않는다
    python experiments/notices_50/measure.py lookup                              # 이슈 6의 두 질문과, 조회로 답하는 문항
    python experiments/notices_50/measure.py report                              # 다른 공고로 답한 수
    python experiments/notices_50/measure.py dropped                             # 색인에서 빠진 48·49번의 주택 목록이 조회로 답해지는지

--count를 붙이면 부르지 않고 입력 토큰만 센다. 같은 입력은 다시 부르지 않는다. search, lookup, report는 API를 부르지 않는다.
떼어 둔 공고 13개는 번호, 쪽, 개수만 남긴다.
"""
import argparse
import hashlib
import json
import re
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from notice_rag import answering, understand  # noqa: E402
from notice_rag.embedding import load_chunks  # noqa: E402
from notice_rag.lookup import look_up, render, units_of  # noqa: E402
from notice_rag.notices import Catalog, squeeze  # noqa: E402
from notice_rag.values import unsupported  # noqa: E402

AS_OF, TOP, WORKERS = date(2026, 12, 31), 5, 4
ISSUE = {"이슈6-1": "SH 행복주택 3차 신청 기간", "이슈6-2": "이전 회차 행복주택 강남구 단지별 보증금과 임대료"}
SCOPES = ("좁히지 않음", "조건으로 좁힘")
read = lambda path: [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()] if Path(path).exists() else []
FINAL = json.loads((ROOT / "eval/final_notices.json").read_text(encoding="utf-8"))
HELD = set(FINAL["final"].values()) | set(FINAL["held_out_with_them"])


def save(name, rows):
    (HERE / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def questions():
    """문항 70개. gold는 정답 공고, 어느 공고인지 말하지 않은 문항은 named가 거짓이다."""
    items = read(ROOT / "eval/dev_questions.jsonl") + read(ROOT / "eval/table_questions.jsonl")
    for i in items:
        i["gold"], i["named"] = sorted({e["doc_id"] for e in i["evidence"]}), "공고" in i["given"]
        assert not HELD & set(i["gold"]), i["id"]
    return items


def condition_key(question):
    """조건 뽑기 실험의 run_conditions.py와 같은 열쇠. 지시문이나 모델이 바뀌면 달라진다."""
    return hashlib.sha256(json.dumps([understand.MODEL, understand.SETTINGS, understand.PROMPT, question], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def load_conditions(asked):
    """→ {문항 번호: 조건}"""
    saved = {r["key"]: r for r in read(ROOT / "experiments/understanding/conditions.jsonl") + read(HERE / "conditions.jsonl")}
    return {i: saved[condition_key(q)] for i, q in asked.items() if condition_key(q) in saved}


def everything():
    return {**{i["id"]: i["question"] for i in questions()}, **ISSUE}


def call_all(jobs, ask):
    """→ (된 것, 안 된 것). 하나가 실패해도 나머지는 끝까지 돈다."""
    def one(job):
        try:
            return {**job, **ask(job)}
        except Exception as error:
            return {**job, "error": f"{type(error).__name__}: {str(error)[:200]}"}
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, jobs))
    failed = [r for r in results if "error" in r]
    for r in failed:
        print(f"- 실패: {r['id']} {r['error']}")
    print(f"이번에 쓴 토큰: 입력 {sum(r.get('input_tokens', 0) for r in results):,} 출력 {sum(r.get('output_tokens', 0) for r in results):,}")
    return [r for r in results if "error" not in r], failed


def count_tokens(client, model, settings, prompts):
    shape = {k: settings[k] for k in ("thinking", "output_config")}
    with ThreadPoolExecutor(WORKERS) as pool:
        counts = list(pool.map(lambda p: client.messages.count_tokens(model=model, messages=[{"role": "user", "content": p}], **shape).input_tokens, prompts))
    print(f"부를 것 {len(prompts)}개, 입력 {sum(counts):,}토큰, 가장 긴 것 {max(counts, default=0):,}")


def run_conditions(args):
    asked = everything()
    todo = [{"id": i, "key": condition_key(q), "question": q} for i, q in asked.items() if i not in load_conditions(asked)]
    print(f"물을 것 {len(todo)}개, 저장해 둔 것 {len(asked) - len(todo)}개")
    client = understand.make_client(args.env_file)
    if args.count:
        return count_tokens(client, understand.MODEL, understand.SETTINGS, [understand.PROMPT.replace("{question}", j["question"]) for j in todo])
    done, failed = call_all(todo, lambda j: {"model": understand.MODEL, **understand.understand(client, j["question"])})
    save("conditions.jsonl", read(HERE / "conditions.jsonl") + done)
    return bool(failed)


def alternate(lists, k):
    """공고마다 찾은 것을 번갈아 담는다. 같은 청크는 한 번만 담는다."""
    found = {}
    for rank in range(max(map(len, lists), default=0)):
        for one in lists:
            if rank < len(one):
                found.setdefault(one[rank][1]["chunk_id"], one[rank])
    return list(found.values())[:k]


def retrieve(searcher, question, choices, pool):
    """choices가 없으면 pool의 모든 공고에서 찾는다. → [(점수, 청크)]"""
    if choices is None:
        return searcher.search(question, TOP, pool)
    return alternate([searcher.search(question, TOP, docs) for docs in ([d for d in c.doc_ids if pool is None or d in pool] for c in choices.values()) if docs], TOP)


def verdict(choices, gold):
    chosen = {d for c in choices.values() for d in c.doc_ids}
    if not all(c.narrowed for c in choices.values()):
        return "못 좁힘"
    return "꼭 맞음" if chosen == set(gold) else "더 있음" if chosen > set(gold) else "빠짐"


def share(n, total):
    return f"{n}/{total} ({n / total:.0%})" if total else "0/0"


def table(name, scopes, lines):
    print(f"\n| {name} | " + " | ".join(scopes) + " |\n|---|" + "---:|" * len(scopes))
    for label, cell in lines:
        print(f"| {label} | " + " | ".join(cell(s) for s in scopes) + " |")


def run_search(args):
    from notice_rag.search import Searcher
    items, catalog, searcher = questions(), Catalog(as_of=AS_OF), Searcher.load("S0")
    conditions, everyone = load_conditions(everything()), sorted({c["doc_id"] for c in searcher.bm25.chunks})
    print(f"청크 S0 {len(searcher.bm25.chunks):,}개, 공고 {len(everyone)}개, 문항 {len(items)}개")
    rows = []
    for item in items:
        choices = catalog.choose_all(conditions[item["id"]]["search"])
        for scope in SCOPES:
            for pool_name, pool in (("50개", None), ("37개", [d for d in everyone if d not in HELD])):
                found = [c for _, c in retrieve(searcher, item["question"], choices if scope == SCOPES[1] else None, pool)]
                rows.append({"id": item["id"], "scope": scope, "pool": pool_name, "gold": item["gold"], "named": item["named"], "choice": verdict(choices, item["gold"]),
                             "chosen": sorted({d for c in choices.values() for d in c.doc_ids}) if scope == SCOPES[1] else [], "top": [[c["doc_id"], c["pages"]] for c in found]})
    save("search.jsonl", rows)
    report_search(rows)


def report_search(rows):
    rows = [r for r in rows if r["named"]]
    other = lambda r: [d for d, _ in r["top"] if d not in r["gold"]]
    keys = [f"{s}, {p}" for s in SCOPES for p in ("50개", "37개")]
    some = {k: [r for r in rows if f"{r['scope']}, {r['pool']}" == k] for k in keys}
    table("찾은 것 (상위 5개)", keys, [
        ("섞임", lambda k: share(sum(bool(other(r)) for r in some[k]), len(some[k]))),
        ("없음", lambda k: share(sum(len(other(r)) == len(r["top"]) for r in some[k]), len(some[k]))),
        ("1위가 다름", lambda k: share(sum(not r["top"] or r["top"][0][0] not in r["gold"] for r in some[k]), len(some[k]))),
        ("다른 공고의 청크", lambda k: share(sum(len(other(r)) for r in some[k]), sum(len(r["top"]) for r in some[k]))),
        ("그 가운데 떼어 둔 공고의 것", lambda k: str(sum(d in HELD for r in some[k] for d in other(r)))),
        ("떼어 둔 공고가 든 문항", lambda k: str(sum(any(d in HELD for d in other(r)) for r in some[k])))])
    chosen = some[f"{SCOPES[1]}, 50개"]
    print("\n공고 고르기: " + ", ".join(f"{v} {sum(r['choice'] == v for r in chosen)}" for v in ("꼭 맞음", "더 있음", "빠짐", "못 좁힘")))
    for r in chosen:
        if r["choice"] != "꼭 맞음":
            print(f"- {r['id']} {r['choice']}: 정답 {', '.join(r['gold'])}, 고른 것 {', '.join(r['chosen']) if len(r['chosen']) < 16 else str(len(r['chosen'])) + '개'}")


def run_answers(args):
    from notice_rag.search import Searcher
    searcher, catalog, conditions = Searcher.load("S0"), Catalog(as_of=AS_OF), load_conditions(everything())
    titles, pool = {d: t for d, t in answering.load_titles().items() if d not in HELD}, None
    pool = sorted(titles)
    jobs = []
    for scope in SCOPES:
        for item in questions():
            choices = catalog.choose_all(conditions[item["id"]]["search"]) if scope == SCOPES[1] else None
            start = time.perf_counter()
            found = retrieve(searcher, item["question"], choices, pool)
            seconds = time.perf_counter() - start
            assert not {c["doc_id"] for _, c in found} & HELD          # 떼어 둔 공고의 글은 밖으로 보내지 않는다
            chosen = [d for d in dict.fromkeys(d for c in choices.values() for d in c.doc_ids) if d in titles] if choices else []
            known = None if not chosen else "공고: " + ", ".join(titles[d] for d in chosen) if len(chosen) <= TOP else f"공고를 하나로 정하지 못했다. 후보 {len(chosen)}개"
            prompt = answering.build_prompt(item["question"], found, titles, known)
            key = hashlib.sha256(json.dumps([answering.MODEL, answering.SETTINGS, prompt], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
            jobs.append({"id": item["id"], "scope": scope, "key": key, "model": answering.MODEL, "search_seconds": round(seconds, 3),
                         "chunks": [[c["chunk_id"], c["doc_id"], c["pages"], round(s, 4)] for s, c in found], "prompt": prompt})
    saved = {r["key"]: r for r in read(HERE / "answers.jsonl")}
    todo = list({j["key"]: j for j in jobs if j["key"] not in saved}.values())
    print(f"물을 것 {len(todo)}개, 저장해 두었거나 입력이 같은 것 {len(jobs) - len(todo)}개")
    client = answering.make_client(args.env_file)
    if args.count:
        return count_tokens(client, answering.MODEL, answering.SETTINGS, [j["prompt"] for j in todo])
    done, failed = call_all(todo, lambda j: answering.write_answer(client, j["prompt"]))
    saved |= {r["key"]: r for r in done}
    save("answers.jsonl", [{k: v for k, v in {**saved[j["key"]], "id": j["id"], "scope": j["scope"]}.items() if k != "prompt"} for j in jobs if j["key"] in saved])
    return bool(failed)


def lost_values(must, text):
    """꼭 들어갈 금액·날짜·비율·호수·시각 가운데 글에 없는 것. 견줄 값이 하나도 없으면 None"""
    want = "\n".join(must)
    counts = [n for n in re.findall(r"(\d+)호", want)]
    hours = re.findall(r"(\d{1,2})시", want)
    if not unsupported(want, []) and not counts and not hours:
        return None
    return unsupported(want, [text]) + [f"{n}호" for n in counts if not re.search(rf"(?<!\d){n}호", text)] + [f"{h}시" for h in hours if not re.search(rf"(?<!\d){int(h)}(시|:)", text)]


def run_lookup(args):
    catalog, conditions = Catalog(as_of=AS_OF), load_conditions(everything())
    text = ["# 이슈 6의 두 질문의 답", "", f"`measure.py lookup`이 쓴 것이다. 기준일 {AS_OF}. 떼어 둔 공고(05번)는 줄의 수와 쪽만 보인다.", ""]
    for i, question in ISSUE.items():
        answer = look_up(question, conditions[i], catalog, HELD)
        found = ", ".join(f"{r['field']}={r['value']}" for r in conditions[i]["search"])
        text += [f"## {question}", "", f"뽑은 조건: {found} · 물은 항목: {', '.join(conditions[i]['asked'])}", "", render(answer), ""]
        print(i, "정답과 견준 결과:", check_issue(i, answer))
    (HERE / "issue6.md").write_text("\n".join(text), encoding="utf-8", newline="\n")

    rows = []
    for item in questions():
        c = conditions[item["id"]]
        if not set(c["asked"]) & {"보증금과 임대료", "공급 호수", "일정"}:
            continue
        answer = look_up(item["question"], c, catalog, HELD)
        gold = [s for s in answer.sections if s.doc_id in item["gold"]]
        lost = lost_values(item["must_include"], "\n".join(x for s in gold for x in s.lines))
        rows.append({"id": item["id"], "asked": c["asked"], "gold": item["gold"], "sections": [[s.doc_id, s.topic, len(s.rows), s.why] for s in answer.sections],
                     "gold_found": {s.doc_id for s in gold if s.rows} == set(item["gold"]), "other_with_rows": sorted({s.doc_id for s in answer.sections if s.lines} - set(item["gold"])),
                     "must_include": item["must_include"], "lost": lost, "answer": render(answer)})
    save("lookup.jsonl", rows)
    right = [r for r in rows if r["gold_found"] and r["lost"] == []]
    print(f"\n조회로 답해 본 문항 {len(rows)}개: 정답 공고의 줄이 있고 꼭 들어갈 값이 모두 있음 {len(right)}, 다른 공고의 줄도 함께 나옴 {sum(bool(r['other_with_rows']) for r in rows)}")
    for r in rows:
        print(f"- {r['id']} {'맞음' if r in right else '값으로 견줄 수 없음' if r['lost'] is None else '못 맞힘'} · 빠진 값 {r['lost']} · 다른 공고 {r['other_with_rows']} · "
              + "; ".join(why for d, _, _, why in r["sections"] if d in r["gold"] and why))


def check_issue(i, answer):
    """gold.jsonl(쪽 그림에서 옮긴 것)과 견준다. → 빠진 것과 더 있는 것"""
    gold = [g for g in read(HERE / "gold.jsonl") if (g["question"] == "일정") == (i == "이슈6-1")]
    rows = [(s.doc_id, r) for s in answer.sections for r in s.rows]
    if i == "이슈6-1":
        ours = {(d, int(r["page"]), r["method"], r["start"], r["end"]) for d, r in rows}
        right = {(g["doc_id"], g["page"], g["method"], g["start"], g["end"]) for g in gold}
    else:
        options = {"기본": "기본", "최대전환(보증금↑)": "전환↑", "최대전환(보증금↓)": "전환↓"}
        number = lambda s: int(re.sub(r"\D", "", s))
        ours = {(d, int(r["page"]), squeeze(r["complex_name"]), r["housing_type"], squeeze(r["target_group"]), options.get(r["rent_option"], r["rent_option"]),
                 int(r["deposit_krw"]) // 1000, int(r["monthly_rent_krw"])) for d, r in rows}
        right = {(g["doc_id"], g["page"], squeeze(g["complex_name"]), g["housing_type"], squeeze(g["target_group"]), g["option"], number(g["deposit_raw"]), number(g["rent_raw"])) for g in gold}
    return {"같음": len(ours & right), "정답에만 있음": sorted(right - ours), "답에만 있음": sorted(ours - right)}


def run_report(args):
    items, rows = {i["id"]: i for i in questions()}, read(HERE / "answers.jsonl")
    text = {c["chunk_id"]: c for d in {d for r in rows for _, d, _, _ in r["chunks"]} for c in load_chunks("S0", d)}
    judged = {(j["scope"], j["id"]): j for j in read(HERE / "judged.jsonl")}
    report_search(read(HERE / "search.jsonl"))
    for r in rows:
        used = [r["chunks"][n - 1] for n in r["used"] if 1 <= n <= len(r["chunks"])]
        gold = set(items[r["id"]]["gold"])
        r["made_up"] = answering.check(items[r["id"]]["question"], [(s, text[c]) for c, _, _, s in r["chunks"]], r)["not_in_found"]
        r["docs"] = {d for _, d, _, _ in used}
        r["flag"] = r["status"] == "answered" and bool(r["docs"] - gold)
        r["only"] = r["flag"] and not r["docs"] & gold
        r["lost"] = lost_values(items[r["id"]]["must_include"], r["answer"])
    some = {s: [r for r in rows if r["scope"] == s and items[r["id"]]["named"]] for s in SCOPES}
    mark = lambda r: judged.get((r["scope"], r["id"]), {}).get("mark")
    lines = [("답함", lambda s: share(sum(r["status"] == "answered" for r in some[s]), len(some[s]))),
             ("되물음 / 없다고 함", lambda s: " / ".join(str(sum(r["status"] == v for r in some[s])) for v in ("need_info", "not_found"))),
             ("다른 공고의 근거를 댄 답 (코드가 고름)", lambda s: str(sum(r["flag"] for r in some[s]))),
             ("그 가운데 다른 공고의 근거만 댄 답", lambda s: str(sum(r["only"] for r in some[s])))]
    if judged:
        lines += [(f"{k}: {what}", lambda s, k=k: str(sum(mark(r) == k for r in some[s])))
                  for k, what in (("가", "**다른 공고로 답함**"), ("나", "다른 공고의 것이라고 밝힘"), ("다", "나눠 답했고 정답도 있음"), ("라", "근거 번호만 더 댐"))]
        lines.append(("가에서 값이 정답과 같은 것", lambda s: str(sum(mark(r) == "가" and judged[r["scope"], r["id"]]["same_value"] for r in some[s]))))
    valued = {s: [r for r in some[s] if r["lost"] is not None] for s in SCOPES}
    lines.append(("꼭 들어갈 값이 모두 있음 (값이 있는 문항에서)", lambda s: share(sum(not r["lost"] for r in valued[s]), len(valued[s]))))
    lines.append(("찾은 근거에 없는 금액·날짜·비율을 말한 답", lambda s: str(sum(bool(r["made_up"]) for r in some[s]))))
    lines.append(("응답 시간 중앙값 / 최대", lambda s: f"{statistics.median(r['seconds'] for r in some[s]):.1f}초 / {max(r['seconds'] for r in some[s]):.1f}초"))
    lines.append(("토큰 입력 / 출력", lambda s: f"{sum(r['input_tokens'] for r in some[s]):,} / {sum(r['output_tokens'] for r in some[s]):,}"))
    table("답 (공고 37개)", SCOPES, lines)
    for r in rows:
        if r["made_up"]:
            print("- 근거에 없는 값:", r["scope"], r["id"], r["made_up"])
    print("\n판정할 답:", ", ".join(f"{r['scope']} {r['id']}" for r in rows if r["flag"]))
    if args.show:
        for r in rows:
            if r["flag"]:
                i = items[r["id"]]
                print(f"\n### {r['scope']} {r['id']} {i['question']}\n정답 공고 {i['gold']} {i['given'].get('공고')}\n댄 근거 {[[d, p] for _, d, p, _ in (r['chunks'][n - 1] for n in r['used'])]}\n답: {r['answer']}\n정답: {i['answer']}")


def run_dropped(args):
    """keep=false라 색인에 없는 주택 목록(48번 52~63쪽, 49번 52~57쪽). 블록의 줄마다 CSV에 같은 금액의 줄이 있는지, 단지 이름으로 물으면 그 집들이 모두 나오는지 본다."""
    catalog = Catalog(as_of=AS_OF)
    for d in ("48", "49"):
        blocks = [b for b in read(ROOT / f"data/processed/blocks/{d}.jsonl") if not b["keep"] and b["kind"] == "table" and b["page_start"] >= 52]
        listed = [(b["block_id"], m[1], line) for b in blocks for line in b["text"].split("\n") if (m := re.match(r"\| (\d+) \|", line))]
        rows = [r for r in catalog.supply[d] if r["level"] == "주택별" and r["status"] == "ok"]
        homes = {(r["complex_name"], r["unit_no"]) for r in rows}
        amount = lambda raw: re.sub(r"\(.*", "", raw).strip()
        in_table = {(b, n): [r for r in rows if r["table_id"] == b and r["table_row"] == n] for b, n, _ in listed}
        missing = [line for b, n, line in listed if not in_table[b, n] or any(amount(r[k]) not in line for r in in_table[b, n] for k in ("deposit_raw", "rent_raw"))]
        silent = []
        for name in sorted({c for c, _ in homes}):
            answer = look_up(f"{name} 보증금", {"asked": ["보증금과 임대료"], "search": [{"notice": 1, "field": "complex", "value": name}], "applicant": []}, catalog, HELD)
            found = {(r["complex_name"], r["unit_no"]) for s in answer.sections if s.doc_id == d for r in s.rows}
            silent += sorted({h for h in homes if h[0] == name} - found)
        print(f"{d}: 빠진 블록 {len(blocks)}개({min(b['page_start'] for b in blocks)}~{max(b['page_end'] for b in blocks)}쪽), 집이 적힌 줄 {len(listed)}, CSV {len(rows)}줄, 호수를 세면 {units_of(catalog.supply[d])[0]}호, "
              f"CSV에 없거나 금액이 다른 줄 {len(missing)}, 단지로 물어 나오지 않는 집 {len(silent)}", *missing[:3], *silent[:3], sep="\n  ")


def main():
    jobs = {"conditions": run_conditions, "search": run_search, "answers": run_answers, "lookup": run_lookup, "report": run_report, "dropped": run_dropped}
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("job", choices=jobs)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--count", action="store_true", help="부르지 않고 입력 토큰만 센다")
    parser.add_argument("--show", action="store_true", help="report에서 판정할 답을 하나씩 보인다")
    args = parser.parse_args()
    return jobs[args.job](args) or 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
