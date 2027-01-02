"""S0, S3, S5b를 공고 50개에서 견준다. 고르는 규칙은 rules_50.md에 있다.

    python experiments/chunking/notices50.py count --env-file 설정_파일      # 답을 받지 않고 입력 토큰만 센다. 점수는 보이지 않는다
    python experiments/chunking/notices50.py search S3                       # 문항마다의 순위를 search_50_S3.jsonl에 적는다. 방법마다 창을 나눠 함께 돌릴 수 있다
    python experiments/chunking/notices50.py report                          # 세 방법의 순위로 표를 낸다
    python experiments/chunking/notices50.py ask S3 --env-file 설정_파일      # 답 받기. 받아 둔 것은 다시 부르지 않는다
    python experiments/chunking/notices50.py blind 작업폴더                   # 어느 방법인지 가린 채점지
    python experiments/chunking/notices50.py score                           # judged_50.jsonl로 맞은 답을 센다
    python experiments/chunking/notices50.py misses S3                       # 근거를 못 찾은 문항마다 순위와 까닭의 단서

공고 고르기, 조건, 지시문은 50개 색인의 measure.py와 같다. 질문의 벡터는 experiments/embedding/questions.npy를 쓴다.
떼어 둔 공고 13개는 번호, 쪽, 수만 남기고, 답을 받을 때는 찾는 곳에서 뺀다.
"""
import argparse
import hashlib
import json
import random
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval"), str(HERE), str(ROOT / "experiments/notices_50"), str(ROOT / "experiments/embedding")]
from check_chunks import load as read  # noqa: E402
from compare import BUDGET, interval, sign_test, with_names  # noqa: E402
from compare_store import question_vectors  # noqa: E402
from measure import AS_OF, HELD, WORKERS, alternate, everything, load_conditions, lost_values, questions, verdict  # noqa: E402
from notice_rag import answering  # noqa: E402
from preprocessing.chunking import passage, token_counter  # noqa: E402
from notice_rag.notices import Catalog  # noqa: E402
from notice_rag.search import METHODS, Searcher  # noqa: E402
from score_search import all_within, any_within, holds, norm, reciprocal  # noqa: E402

STRATEGIES = ("S0", "S3", "S5b")
SCOPES = ("좁히지 않음", "조건으로 좁힘", "정답 공고로 좁힘")
POOLS = ("50개", "37개")
MAIN = (SCOPES[1], "50개")
CUTS, DEEP = (5, 8, 10), 30
CAP = 600_000          # 이 작업에서 쓸 수 있는 입력과 출력 토큰의 합
ANSWERS, JUDGED = HERE / "answers_50.jsonl", HERE / "judged_50.jsonl"
S0_ANSWERS = ROOT / "experiments/notices_50/answers.jsonl"
WRONG = ("다른 값", "못 찾음", "모자람", "안 물음")
GROUPS = {"개발": "dev", "표": "tbl"}
SEED = 20270101


def rows_of(path):
    return read(path) if path.exists() else []


def read_search():
    return [r for s in STRATEGIES for r in read(HERE / f"search_50_{s}.jsonl")]


def write(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


@lru_cache(1)
def setting():
    """→ (문항, {문항 번호: 고른 공고}, 질문 → 벡터)"""
    items, catalog, conditions = questions(), Catalog(as_of=AS_OF), load_conditions(everything())
    vectors = question_vectors()
    assert len(vectors) == len(items)
    encoded = dict(zip((i["question"] for i in items), vectors))
    return items, {i["id"]: catalog.choose_all(conditions[i["id"]]["search"]) for i in items}, encoded.__getitem__


def searcher_of(strategy):
    searcher = Searcher.load(strategy)
    searcher.encode = setting()[2]
    return searcher


def find(searcher, item, scope, pool, k, method="hybrid"):
    """→ [(점수, 청크)]. pool이 None이면 모든 공고. 조건으로 좁힐 때 공고 둘을 말한 문항은 공고마다 찾아 번갈아 담는다."""
    if scope == SCOPES[0]:
        return searcher.search(item["question"], k, pool, method)
    if scope == SCOPES[2]:
        return searcher.search(item["question"], k, item["gold"], method)
    lists = [[d for d in c.doc_ids if pool is None or d in pool] for c in setting()[1][item["id"]].values()]
    return alternate([searcher.search(item["question"], k, docs, method) for docs in lists if docs], k)


def has_words(chunk, evidence):
    """인용문의 낱말이 모두 든 같은 쪽의 청크. 합쳐진 칸 때문에 인용문이 뽑은 표와 이어지지 않는 문항에만 참고로 쓴다."""
    text = norm(chunk["text_raw"])
    return chunk["doc_id"] == evidence["doc_id"] and evidence["page"] in chunk["pages"] and all(norm(w) in text for w in evidence["quote"].split())


def run_search(args):
    count_tokens = token_counter()
    size = lambda chunk: count_tokens(passage(chunk)) - count_tokens("")
    items, choices, _ = setting()
    blocks = {d: read(ROOT / f"data/processed/blocks/{d}.jsonl") for d in {d for i in items for d in i["gold"]}}
    for strategy in args.strategy or STRATEGIES:
        searcher, out = searcher_of(strategy), []
        everyone = sorted({c["doc_id"] for c in searcher.bm25.chunks})
        by_doc = {d: [c for c in searcher.bm25.chunks if c["doc_id"] == d] for d in blocks}
        for item in items:
            whole = [any(holds(c, e) for c in by_doc[e["doc_id"]]) for e in item["evidence"]]
            for scope in SCOPES:
                for name, pool in ((POOLS[0], None), (POOLS[1], [d for d in everyone if d not in HELD])):
                    if scope == SCOPES[2] and pool:
                        continue
                    row = {"id": item["id"], "strategy": strategy, "scope": scope, "pool": name, "whole": whole, "ranks": {}}
                    for method in METHODS:
                        found = [c for _, c in find(searcher, item, scope, pool, DEEP, method)]
                        row["ranks"][method] = [next((n for n, c in enumerate(found, 1) if holds(c, e)), None) for e in item["evidence"]]
                        if method != "hybrid":
                            continue
                        # 점수를 본 뒤에 더한 참고용(rules_50.md의 `나중에 고친 것`)
                        row["loose"] = [r if whole[k] else next((n for n, c in enumerate(found, 1) if has_words(c, item["evidence"][k])), None) for k, r in enumerate(row["ranks"]["hybrid"])]
                        row["top"] = [[c["chunk_id"], c["doc_id"], c["pages"]] for c in found[:max(CUTS)]]
                        row["tokens"], inside, total = [sum(map(size, found[:k])) for k in CUTS], [], 0
                        for c in found:
                            total += size(c)
                            if total > BUDGET:
                                break
                            inside.append(c)
                        row["same_size"] = all(any(holds(c, e) for c in inside) for e in item["evidence"])
                        mine = [c for c in found[:5] if c["doc_id"] in item["gold"]]
                        row["named"] = with_names(item, mine, blocks)[0]
                        # 참고용(점수를 본 뒤에 더함): 되풀이한 열 이름 없이 절 제목만 넘겼다면
                        only_title = lambda chunks: [{**c, "context": " > ".join(c["section_path"]) if "context" in c else ""} for c in chunks]
                        row["named_title"], row["tokens_title"] = with_names(item, only_title(mine), blocks)[0], sum(map(size, only_title(found[:5])))
                    out.append(row)
        print(f"{strategy}: 청크 {len(searcher.bm25.chunks):,}개, 공고 {len(everyone)}개", flush=True)
        write(HERE / f"search_50_{strategy}.jsonl", out)
        if strategy == "S0":
            same_as_before(out)


def same_as_before(rows):
    """S0이 50개 색인에서 찾은 것과 같은지. 다르면 견주는 바탕이 달라진 것이다."""
    ours = {(r["id"], r["scope"], r["pool"]): [t[1:] for t in r["top"][:5]] for r in rows}
    before = {(r["id"], r["scope"], r["pool"]): r["top"] for r in read(ROOT / "experiments/notices_50/search.jsonl")}
    print("S0의 상위 5개가 50개 색인과 다른 것:", sum(ours[k] != v for k, v in before.items()), "/", len(before))


def table(name, columns, lines):
    print(f"\n| {name} | " + " | ".join(columns) + " |\n|---|" + "---:|" * len(columns))
    for label, cell in lines:
        print(f"| {label} | " + " | ".join(str(cell(c)) for c in columns) + " |")


def changed(old, new):
    return sorted(i for i in old if new[i] and not old[i]), sorted(i for i in old if old[i] and not new[i])


def pairs(hits, names=STRATEGIES):
    """hits: {방법: {문항: 맞음}} → 짝마다 좋아진 문항과 나빠진 문항"""
    for a, b in ((names[0], names[1]), (names[0], names[2]), (names[1], names[2])):
        if a in hits and b in hits:
            better, worse = changed(hits[a], hits[b])
            print(f"- {a} → {b}: 좋아짐 {len(better)} / 나빠짐 {len(worse)}, 차이 {len(better) - len(worse):+d} (부호검정 p={sign_test(len(better), len(worse)):.2f})"
                  f"\n  - 좋아짐 {' '.join(better) or '없음'}\n  - 나빠짐 {' '.join(worse) or '없음'}")


def run_report(args):
    rows = {(r["strategy"], r["scope"], r["pool"], r["id"]): r for r in read_search()}
    ids = [i["id"] for i in setting()[0]]
    print(f"\n문항 {len(ids)}개(개발 20, 표 50), 합친 검색. `모두 k`는 근거가 빠짐없이 상위 k개에 든 문항이다.")
    for scope in SCOPES:
        for pool in POOLS[:1] if scope == SCOPES[2] else POOLS:
            some = {s: [rows[s, scope, pool, i] for i in ids] for s in STRATEGIES}
            hybrid = lambda s, group="": [r["ranks"]["hybrid"] for r in some[s] if r["id"].startswith(group)]
            n = len(ids)
            lines = [(f"모두 {k}", lambda s, k=k: f"{sum(all_within(r, k) for r in hybrid(s))}/{n}") for k in CUTS]
            lines += [("모두 5의 95% 구간", lambda s: interval(sum(all_within(r, 5) for r in hybrid(s)), n))]
            lines += [(f"{name} 모두 {k}", lambda s, g=g, k=k: f"{sum(all_within(r, k) for r in hybrid(s, g))}/{len(hybrid(s, g))}") for name, g in GROUPS.items() for k in (5, 10)]
            lines += [("하나라도 5", lambda s: sum(any_within(r, 5) for r in hybrid(s))),
                      ("MRR@10", lambda s: f"{sum(v if (v := reciprocal(r)) >= .1 else 0 for r in hybrid(s)) / n:.3f}"),
                      ("벡터만 / BM25만, 모두 5", lambda s: " / ".join(str(sum(all_within(r["ranks"][m], 5) for r in some[s])) for m in ("vector", "bm25"))),
                      ("상위 5개에 행과 열 이름까지", lambda s: sum(r["named"] for r in some[s])),
                      ("참고: 열 이름 없이 절 제목만 넘기면, 행과 열 이름까지", lambda s: sum(r["named_title"] for r in some[s])),
                      ("참고: 열 이름 없이 절 제목만 넘기면, 상위 5개의 토큰", lambda s: f"{statistics.mean(r['tokens_title'] for r in some[s]):,.0f}"),
                      ("같은 분량(1,500토큰)", lambda s: sum(r["same_size"] for r in some[s])),
                      ("상위 5 / 8 / 10개의 토큰", lambda s: " / ".join(f"{statistics.mean(r['tokens'][k] for r in some[s]):,.0f}" for k in range(len(CUTS))))]
            lines += [(f"참고: 인용문이 이어지지 않는 5문항을 낱말로 찾으면, 모두 {k}", lambda s, k=k: f"{sum(all_within(r['loose'], k) for r in some[s])}/{n}") for k in CUTS]
            table(f"{scope}, {pool}", STRATEGIES, lines)
            for title, hit in [("모두 5", lambda r: all_within(r["ranks"]["hybrid"], 5)), ("모두 10", lambda r: all_within(r["ranks"]["hybrid"], 10)), ("같은 분량", lambda r: r["same_size"])]:
                if (scope, pool) != MAIN and title != "모두 5":
                    continue
                print(f"\n{title}:")
                pairs({s: {r["id"]: hit(r) for r in some[s]} for s in STRATEGIES})
    print("\n어느 청크에도 온전히 없는 근거가 있는 문항(어떤 검색으로도 못 찾음):")
    for s in STRATEGIES:
        print(f"- {s}: {' '.join(i for i in ids if not all(rows[s, *MAIN, i]['whole'])) or '없음'}")
    return False


# ---- 답 ----

def jobs_of(strategy, k):
    items, choices, _ = setting()
    titles = {d: t for d, t in answering.load_titles().items() if d not in HELD}
    searcher, pool, jobs = searcher_of(strategy), sorted(titles), []
    for item in items:
        start = time.perf_counter()
        found = find(searcher, item, SCOPES[1], pool, k)
        seconds = time.perf_counter() - start
        assert not {c["doc_id"] for _, c in found} & HELD          # 떼어 둔 공고의 글은 밖으로 보내지 않는다
        chosen = [d for d in dict.fromkeys(d for c in choices[item["id"]].values() for d in c.doc_ids) if d in titles]
        known = None if not chosen else "공고: " + ", ".join(titles[d] for d in chosen) if len(chosen) <= 5 else f"공고를 하나로 정하지 못했다. 후보 {len(chosen)}개"
        prompt = answering.build_prompt(item["question"], found, titles, known)
        key = hashlib.sha256(json.dumps([answering.MODEL, answering.SETTINGS, prompt], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        jobs.append({"id": item["id"], "strategy": strategy, "k": k, "scope": SCOPES[1], "key": key, "model": answering.MODEL, "search_seconds": round(seconds, 3),
                     "chunks": [[c["chunk_id"], c["doc_id"], c["pages"], round(s, 4)] for s, c in found], "prompt": prompt})
    return jobs


def count(client, jobs):
    shape = {k: answering.SETTINGS[k] for k in ("thinking", "output_config")}
    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(lambda j: client.messages.count_tokens(model=answering.MODEL, messages=[{"role": "user", "content": j["prompt"]}], **shape).input_tokens, jobs))


def run_count(args):
    client = answering.make_client(args.env_file)
    before = {r["id"]: r["key"] for r in read(S0_ANSWERS) if r["scope"] == SCOPES[1]}
    same = jobs_of("S0", 5)
    print("S0의 입력이 50개 색인에서 넘긴 것과 다른 문항:", sum(before[j["id"]] != j["key"] for j in same), "/", len(same))
    for strategy in STRATEGIES:
        for k in CUTS:
            counts = count(client, jobs_of(strategy, k))
            print(f"{strategy}, 상위 {k}개: 입력 {sum(counts):,}토큰, 가장 긴 것 {max(counts):,}", flush=True)


def spent(rows):
    return sum(r["input_tokens"] + r["output_tokens"] for r in rows)


def run_ask(args):
    """한 방법의 답을 섞은 차례로 12개씩 받아 저장한다. 다음 묶음까지 부르면 한도를 넘을 것 같으면 멈춘다."""
    client, saved = answering.make_client(args.env_file), {r["key"]: r for r in rows_of(ANSWERS)}
    jobs = jobs_of(args.strategy[0], args.k)
    random.Random(SEED).shuffle(jobs)
    if args.only:          # 차례 밖에서 따로 받는 문항. 고르는 데는 쓰지 않는다
        jobs = [{**j, "extra": True} for j in jobs if j["id"] in args.only]
    todo = [j for j in jobs if j["key"] not in saved]
    counts = count(client, todo)
    print(f"부를 것 {len(todo)}개, 입력 {sum(counts):,}토큰. 지금까지 쓴 것 {spent(saved.values()):,} / {CAP:,}")

    def one(job):
        for trial in range(3):
            try:
                return {**job, **answering.write_answer(client, job["prompt"])}
            except Exception as error:
                failure = f"{type(error).__name__}: {str(error)[:160]}"
                time.sleep(3 * 2 ** trial)
        return {**job, "error": failure}

    failed = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for n in range(0, len(todo), 12):
            batch = todo[n:n + 12]
            if spent(saved.values()) + sum(counts[n:n + 12]) + 500 * len(batch) > CAP:
                print(f"한도에 가까워 멈춤. 남은 문항: {' '.join(j['id'] for j in todo[n:])}")
                break
            for row in pool.map(one, batch):
                if "error" in row:
                    failed.append(row)
                else:
                    saved[row["key"]] = {k: v for k, v in row.items() if k != "prompt"}
            write(ANSWERS, sorted(saved.values(), key=lambda r: (r["strategy"], r["k"], r["id"])))
            print(f"{min(n + 12, len(todo))}/{len(todo)}, 쓴 토큰 {spent(saved.values()):,}", flush=True)
    for r in failed:
        print(f"- 실패: {r['id']} {r['error']}")
    return bool(failed)


def answers(k=5):
    """→ {(방법, 문항): 답}. S0은 50개 색인에서 받은 것이다."""
    found = {("S0", r["id"]): {**r, "strategy": "S0"} for r in read(S0_ANSWERS) if r["scope"] == SCOPES[1]}
    return found | {(r["strategy"], r["id"]): r for r in rows_of(ANSWERS) if r["k"] == k}


def code_of(row):
    return hashlib.sha256(f"{SEED} {row['id']} {row['strategy']} {row.get('k', 5)}".encode()).hexdigest()[:8]


def run_blind(args):
    """채점지: 문항마다 답을 섞어 두고, 정답의 쪽과 답들이 댄 쪽의 그림을 함께 둔다. 어느 방법인지, 근거의 번호와 쪽, 시간은 넣지 않는다."""
    import pymupdf
    out, rows, sheet, pages = args.folder, answers(), [], {}
    out.mkdir(parents=True, exist_ok=True)
    for item in setting()[0]:
        some = sorted((r for (_, i), r in rows.items() if i == item["id"]), key=code_of)
        wanted = {(e["doc_id"], e["page"]) for e in item["evidence"]} | {(r["chunks"][n - 1][1], p) for r in some for n in r["used"] if 1 <= n <= len(r["chunks"]) for p in r["chunks"][n - 1][2]}
        assert not {d for d, _ in wanted} & HELD
        for d, p in wanted:
            pages.setdefault(d, set()).add(p)
        sheet.append({"id": item["id"], "group": item["group"], "question": item["question"], "right_answer": item["answer"], "must_include": item["must_include"], "missing": item["missing"],
                      "evidence": [[e["doc_id"], e["page"], e["quote"]] for e in item["evidence"]], "images": [f"{d}-{p:02d}.png" for d, p in sorted(wanted)],
                      "answers": {code_of(r): r["answer"] for r in some}})
    for d, some in pages.items():
        with pymupdf.open(next((ROOT / "data/raw").rglob(f"{d}_*.pdf"))) as pdf:
            for p in some:
                pdf[p - 1].get_pixmap(dpi=100).save(out / f"{d}-{p:02d}.png")
    random.Random(SEED).shuffle(sheet)
    half = len(sheet) // 2
    write(out / "sheet_1.jsonl", sheet[:half])
    write(out / "sheet_2.jsonl", sheet[half:])
    print(f"문항 {len(sheet)}개, 답 {sum(len(s['answers']) for s in sheet)}개, 쪽 그림 {sum(map(len, pages.values()))}장")


def verdicts():
    """{번호: (맞음, 틀린 종류)}. 둘이 다르면 셋째까지 보고 많은 쪽을 따른다."""
    votes, found = {}, {}
    for r in rows_of(JUDGED):
        votes.setdefault(r["code"], {})[r["by"]] = r
    for code, given in votes.items():
        marks = Counter(r["correct"] for r in given.values())
        if len(given) < 2 or marks[True] == marks[False]:
            raise SystemExit(f"판정이 모자람: {code} {dict(marks)}")
        right = marks[True] > marks[False]
        found[code] = right, None if right else Counter(r["wrong"] for r in given.values() if not r["correct"]).most_common(1)[0][0]
    return found


def run_score(args):
    items, rows, judged = {i["id"]: i for i in setting()[0]}, answers(), verdicts()
    names = [s for s in STRATEGIES if any(k[0] == s for k in rows)]
    mark = {k: judged[code_of(r)] for k, r in rows.items()}
    ranks = {(r["strategy"], r["id"]): all_within(r["ranks"]["hybrid"], 5) for r in read_search() if (r["scope"], r["pool"]) == (SCOPES[1], "37개")}
    text = {s: {c["chunk_id"]: c for c in Searcher.load(s).bm25.chunks} for s in names}

    def cited(s, i):
        used = [rows[s, i]["chunks"][n - 1] for n in rows[s, i]["used"] if 1 <= n <= len(rows[s, i]["chunks"])]
        return bool({(d, p) for _, d, ps, _ in used for p in ps} & {(e["doc_id"], e["page"]) for e in items[i]["evidence"]}), any(d not in items[i]["gold"] for _, d, _, _ in used)

    def made_up(s, i):
        return answering.check(items[i]["question"], [(x, text[s][c]) for c, _, _, x in rows[s, i]["chunks"]], rows[s, i])["not_in_found"]

    def show(title, names, ids):
        share = lambda s, some: f"{sum(mark[s, i][0] for i in some)}/{len(some)}"
        total = lambda s, test: sum(bool(test(s, i)) for i in ids)
        real = lambda s: [rows[s, i]["seconds"] for i in ids if rows[s, i]["input_tokens"]]          # 저장해 둔 답을 돌려받은 것은 시간에서 뺀다
        lines = [("**완전히 맞은 답**", lambda s: share(s, ids))]
        lines += [(name, lambda s, g=g: share(s, [i for i in ids if i.startswith(g)])) for name, g in GROUPS.items()]
        lines += [(f"개발 {g}", lambda s, g=g: share(s, [i for i in ids if i.startswith("dev") and items[i]["group"] == g])) for g in "ABCD"]
        lines += [(f"틀린 답: {w}", lambda s, w=w: total(s, lambda s, i: mark[s, i][1] == w)) for w in WRONG]
        lines += [("근거를 모두 찾은 문항에서 맞음", lambda s: share(s, [i for i in ids if ranks[s, i]])),
                  ("다 못 찾은 문항에서 맞음", lambda s: share(s, [i for i in ids if not ranks[s, i]])),
                  ("답함 / 되물음 / 없다고 함", lambda s: " / ".join(str(total(s, lambda s, i, v=v: rows[s, i]["status"] == v)) for v in ("answered", "need_info", "not_found"))),
                  ("정답의 쪽이 든 근거를 댄 답", lambda s: total(s, lambda s, i: cited(s, i)[0])), ("다른 공고의 근거를 댄 답", lambda s: total(s, lambda s, i: cited(s, i)[1])),
                  ("찾은 근거에 없는 금액·날짜·비율을 말한 답", lambda s: total(s, made_up)),
                  ("응답 시간 중앙값 / 최대", lambda s: f"{statistics.median(real(s)):.1f}초 / {max(real(s)):.1f}초"),
                  ("토큰 입력 / 출력", lambda s: " / ".join(f"{sum(rows[s, i][k] for i in ids):,}" for k in ("input_tokens", "output_tokens")))]
        table(title, names, lines)
        print("\n맞은 답:")
        pairs({s: {i: mark[s, i][0] for i in ids} for s in names})

    full = [s for s in names if all((s, i) in rows for i in items)]
    show(f"답 (조건으로 좁힘, 공고 37개, 상위 5개), {len(items)}문항", full, list(items))
    if full != names:
        both = [i for i in items if all((s, i) in rows and not rows[s, i].get("extra") for s in names)]
        extra = [i for i in items if any(rows.get((s, i), {}).get("extra") for s in names)]
        print("\n차례 밖에서 따로 받은 문항(고르는 데 쓰지 않음): " + ("; ".join(f"{i} " + ", ".join(f"{s} {'맞음' if mark[s, i][0] else '틀림'}" for s in names) for i in extra) or "없음"))
        print(f"\n받지 못한 문항(NOT_RUN): {[(s, i) for s in names for i in items if (s, i) not in rows]}")
        show(f"모두 받은 {len(both)}문항", names, both)
    print("\n맞다고 했는데 꼭 들어갈 값이 글자로는 없는 답(표기를 다시 볼 것):", [(s, i, lost) for (s, i), (ok, _) in mark.items() if ok and (lost := lost_values(items[i]["must_include"], rows[s, i]["answer"]))] or "없음")
    print("근거에 없는 값:", [(s, i, m) for s, i in rows if (m := made_up(s, i))] or "없음")
    print("\n| 문항 | " + " | ".join(names) + " |\n|---|" + "---|" * len(names))
    for i in items:
        print(f"| {i} | " + " | ".join("NOT_RUN" if (s, i) not in rows else ("근거 있음" if ranks[s, i] else "근거 없음") + " · " + ("맞음" if mark[s, i][0] else f"틀림({mark[s, i][1]})") for s in names) + " |")


def run_misses(args):
    """조건으로 좁혀도 근거를 다 못 찾은 문항. 순위는 끝까지 센다. 떼어 둔 공고의 청크는 번호와 쪽만 보인다."""
    strategy, (items, choices, _) = args.strategy[0], setting()
    searcher = searcher_of(strategy)
    everything_in = len(searcher.bm25.chunks)
    for item in items:
        found = {m: [c for _, c in find(searcher, item, SCOPES[1], None, everything_in, m)] for m in METHODS}
        place = lambda e, m: next((n for n, c in enumerate(found[m], 1) if holds(c, e)), None)
        ranks = [[place(e, m) for m in ("hybrid", "vector", "bm25")] for e in item["evidence"]]
        if all_within([r[0] for r in ranks], args.k):
            continue
        print(f"\n### {item['id']} [{item['group']} {item['topic']}] {item['question']}\n공고 고르기: {verdict(choices[item['id']], item['gold'])}")
        for e, (h, v, b) in zip(item["evidence"], ranks):
            home, how = next((c for c in searcher.bm25.chunks if holds(c, e)), None), "든"
            if home is None:
                home, how = next((c for c in searcher.bm25.chunks if has_words(c, e)), None), "온전히는 없고, 낱말이 모두 든"
                h, v, b = (next((n for n, c in enumerate(found[m], 1) if has_words(c, e)), None) for m in ("hybrid", "vector", "bm25"))
            print(f"  근거 {e['doc_id']}번 {e['page']}쪽: 합친 것 {h or '-'}, 벡터 {v or '-'}, BM25 {b or '-'} | {e['quote'][:70]}"
                  + (f"\n     {how} 청크 {home['chunk_id']} {' > '.join(home['section_path'])[-60:]} | {' '.join(home['text_raw'].split())[:110]}" if home else "\n     온전히 든 청크가 없음"))
        for n, c in enumerate(found["hybrid"][:5], 1):
            what = "(떼어 둔 공고)" if c["doc_id"] in HELD else f"{' > '.join(c['section_path'])[-50:]} | {' '.join(c['text_raw'].split())[:80]}"
            print(f"  {n}위 {c['chunk_id']} {c['pages']}쪽 {what}")


def main():
    steps = {"count": run_count, "search": run_search, "report": run_report, "ask": run_ask, "blind": run_blind, "score": run_score, "misses": run_misses}
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=steps)
    parser.add_argument("strategy", nargs="*", help="search, ask, misses에서는 방법, blind에서는 작업폴더")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--only", nargs="+", metavar="문항", help="ask에서 이 문항만 받아 따로 표시한다")
    args = parser.parse_args()
    args.folder = Path(args.strategy[0]) if args.strategy else None
    return steps[args.step](args) or 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
