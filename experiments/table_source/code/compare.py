"""가와 나로 같은 문항 50개에 답해 견준다. 규칙은 ../compare_rules.md.

    python compare.py index                          # 블록 → 청크 → 벡터. 작업폴더에만 둔다
    python compare.py look                           # LLM 없이: 가에서 닿을 수 있는 쪽 점수, 두 입력이 같은 문항 수
    python compare.py count --env-file 설정_파일      # 답을 받지 않고 입력 토큰만 센다
    python compare.py ask --env-file 설정_파일        # 답 150개를 받아 ../answers.jsonl에 둔다. 받아 둔 것은 다시 부르지 않는다
    python compare.py blind                          # 어느 쪽인지 가린 채점지를 작업폴더에 만든다
    python compare.py score                          # ../judged.jsonl(판정)로 결과 표를 낸다
    python compare.py why                            # 판정 뒤에: 답이 바뀌고 틀린 까닭을 센다(index가 만든 청크가 있어야 한다)

인터넷이 막혀 모델 확인에서 멈추면 HF_HUB_OFFLINE=1을 준다(받아 둔 모델만 쓴다).
작업폴더는 ~/.cache/notice_rag/table_source이고 --work로 바꾼다. 검색, 지시문, LLM 설정은 기준선 측정의 코드를 그대로 부른다.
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
from math import comb
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "experiments/table_source"
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from notice_rag.answering import MODEL, SETTINGS, TOP_K, build_prompt, load_titles, make_client, write_answer  # noqa: E402
from notice_rag.bm25 import BM25Index  # noqa: E402
from notice_rag.embedding import Embedder, load_chunks, save_vectors, vector_folder  # noqa: E402
from notice_rag.memory_index import MemoryIndex  # noqa: E402
from notice_rag.search import Searcher, question_encoder  # noqa: E402
from page_parts import fixed_chunks, pages_of  # noqa: E402

SIDES = {"가": "pdf", "나": "hwp"}
RUNS = {"가1": "가", "가2": "가", "나": "나"}
SEED, WORKERS, TRIES = 20270107, 4, 4
ANSWERS, JUDGED = FOLDER / "answers.jsonl", FOLDER / "judged.jsonl"
KINDS = {"nested": "표 안의 표", "crossing": "쪽을 넘는 표", "plain": "평범한 표"}
WRONG = ("다른 값", "못 찾음", "모자람")
STRATEGY = "S0"
read = lambda path: [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")


def index(work):
    """가와 나의 글이 같은 청크는 벡터를 한 번만 만든다."""
    embedder, known = Embedder(), {}
    for side in SIDES.values():
        for file in sorted((FOLDER / "blocks" / side).glob("*.jsonl")):
            write(work / side / "chunks" / STRATEGY / file.name, fixed_chunks(read(file)))
            chunks = load_chunks(STRATEGY, file.stem, work / side / "chunks")
            new = list(dict.fromkeys(c["text_for_index"] for c in chunks if c["text_for_index"] not in known))
            known.update(zip(new, embedder.encode(new, "passage")) if new else ())
            save_vectors(vector_folder(STRATEGY, work / side / "vectors"), file.stem, chunks, np.stack([known[c["text_for_index"]] for c in chunks]))
        print(side, "청크", sum(1 for f in (work / side / "chunks" / STRATEGY).glob("*.jsonl") for _ in open(f, encoding="utf-8")), flush=True)


def searchers(work):
    encode = question_encoder()
    found = {}
    for name, side in SIDES.items():
        memory = MemoryIndex.load(STRATEGY, work / side / "chunks", work / side / "vectors")
        found[name] = Searcher(memory, BM25Index(memory.chunks), encode)
    return found


def inputs(work, items):
    """{(가/나, 문항): (찾은 것, LLM에 넘길 글)}. 문항이 말한 공고에서만 찾는다(기준선 측정의 `좁힘`)."""
    titles, made = load_titles(), {}
    for name, searcher in searchers(work).items():
        for item in items:
            docs = sorted({e["doc_id"] for e in item["evidence"]})
            found = searcher.search(item["question"], TOP_K, docs)
            made[name, item["id"]] = found, build_prompt(item["question"], found, titles, "공고: " + ", ".join(titles[d] for d in docs))
    return made


def look(work, items):
    made = inputs(work, items)
    page = {i["id"]: i["evidence"][0]["page"] for i in items}
    hit = [i for i in page if any(page[i] in c["pages"] for _, c in made["가", i][0])]
    print(f"가: 정답의 쪽이 든 청크가 상위 {TOP_K}개에 있는 문항 {len(hit)}/{len(items)} — 쪽 점수가 닿을 수 있는 가장 높은 값")
    print("가와 나의 입력이 글자까지 같은 문항", sum(made["가", i][1] == made["나", i][1] for i in page))


def jobs_of(work, items):
    """부를 것 150개를 정해 둔 난수로 섞은 차례로"""
    made, jobs = inputs(work, items), []
    for run, name in RUNS.items():
        for item in items:
            found, prompt = made[name, item["id"]]
            key = hashlib.sha256(json.dumps([MODEL, SETTINGS, prompt], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
            jobs.append({"id": item["id"], "run": run, "key": key, "chunks": [[c["chunk_id"], round(s, 4), c["pages"]] for s, c in found], "prompt": prompt})
    random.Random(SEED).shuffle(jobs)
    return jobs


def count(work, items, client):
    jobs, shape = jobs_of(work, items), {k: SETTINGS[k] for k in ("thinking", "output_config")}
    with ThreadPoolExecutor(WORKERS) as pool:
        counts = list(pool.map(lambda j: client.messages.count_tokens(model=MODEL, messages=[{"role": "user", "content": j["prompt"]}], **shape).input_tokens, jobs))
    for run in RUNS:
        print(run, f"{sum(n for n, j in zip(counts, jobs) if j['run'] == run):,}토큰")
    print(f"부를 것 {len(jobs)}개, 입력 {sum(counts):,}토큰, 가장 긴 것 {max(counts):,}")


def ask(work, items, client):
    """받아 둔 답(문항, 차례, 입력이 같은 것)은 두고 나머지만 부른다. 받을 때마다 저장한다."""
    from anthropic import APIError
    jobs = jobs_of(work, items)
    saved = {(r["id"], r["run"], r["key"]): r for r in (read(ANSWERS) if ANSWERS.exists() else [])}
    todo = [j for j in jobs if (j["id"], j["run"], j["key"]) not in saved]
    print(f"부를 것 {len(todo)}개, 받아 둔 것 {len(jobs) - len(todo)}개", flush=True)

    def one(job):
        for trial in range(TRIES):
            try:
                return {**job, "model": MODEL, **write_answer(client, job["prompt"])}
            except APIError as error:
                failure = f"{type(error).__name__}: {str(error)[:160]}"
                time.sleep(5 * 2 ** trial)
            except (RuntimeError, ValueError) as error:          # 형식대로 끝나지 않은 답. 규칙대로 틀린 것으로 센다
                return {**job, "model": MODEL, "answer": f"(답이 나오지 않음: {error})", "used": [], "status": "broken", "seconds": 0, "input_tokens": 0, "output_tokens": 0}
        return {**job, "error": failure}

    failed = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, row in enumerate(pool.map(one, todo), 1):
            if "error" in row:
                failed.append(row)
            else:
                saved[row["id"], row["run"], row["key"]] = {k: v for k, v in row.items() if k != "prompt"}
            if n % 25 == 0 or n == len(todo):
                write(ANSWERS, sorted((r for k, r in saved.items() if k in {(j["id"], j["run"], j["key"]) for j in jobs}), key=lambda r: (r["id"], r["run"])))
                print(f"{n}/{len(todo)}", flush=True)
    print(f"저장 {len(saved)}/{len(jobs)}, 실패 {[(r['id'], r['run'], r['error']) for r in failed]}")
    print(f"토큰 입력 {sum(r['input_tokens'] for r in saved.values()):,} 출력 {sum(r['output_tokens'] for r in saved.values()):,}")


def code_of(row):
    return hashlib.sha256(f"{SEED} {row['id']} {row['run']}".encode()).hexdigest()[:8]


def blind(work, items):
    """채점지: 문항마다 답 셋을 섞어 둔다. 어느 쪽인지, 쪽, 근거 번호, 시간은 넣지 않는다."""
    import pymupdf
    by_id, rows = {i["id"]: i for i in items}, read(ANSWERS)
    if len(rows) != len(items) * len(RUNS):
        raise SystemExit(f"답이 모자람: {len(rows)}")
    out = work / "blind"
    out.mkdir(parents=True, exist_ok=True)
    sheet = []
    for i in items:
        doc_id, table = i["evidence"][0]["doc_id"], i["table"]
        pages = sorted({*table["pages"], i["evidence"][0]["page"], *(n["page"] for n in table["names"])})
        with pymupdf.open(next((ROOT / "data/raw").rglob(f"{doc_id}_*.pdf"))) as pdf:
            for page in pages:
                pdf[page - 1].get_pixmap(dpi=110).save(out / f"{doc_id}-{page:02d}.png")
        answers = sorted((r for r in rows if r["id"] == i["id"]), key=code_of)
        sheet.append({"id": i["id"], "question": i["question"], "right_answer": i["answer"], "must_include": i["must_include"],
                      "quote": i["evidence"][0]["quote"], "images": [f"{doc_id}-{p:02d}.png" for p in pages], "answers": {code_of(r): r["answer"] for r in answers}})
    write(out / "sheet.jsonl", sheet)
    print("채점지", out, len(by_id), "문항")


def cited(item, row):
    """(규칙대로 맞음, 두 쪽 이내를 뺀 맞음)"""
    used = [row["chunks"][n - 1] for n in row["used"] if 1 <= n <= len(row["chunks"])]
    pages = {p for *_, chunk_pages in used for p in chunk_pages}
    inside = item["evidence"][0]["page"] in pages
    return inside and len(pages) <= 2, inside


def sign_test(better, worse):
    n, k = better + worse, min(better, worse)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0


def verdicts():
    """채점자의 판정 → {번호: (맞음, 틀린 종류)}. 둘이 같으면 그대로, 다르면 셋째를 더해 많은 쪽을 따른다."""
    votes, found = {}, {}
    for r in read(JUDGED):
        votes.setdefault(r["code"], {})[r["by"]] = r
    for code, given in votes.items():
        marks = Counter(r["correct"] for r in given.values())
        if len(given) < 2 or marks[True] == marks[False]:
            raise SystemExit(f"판정이 모자람: {code} {marks}")
        right = marks[True] > marks[False]
        kinds = Counter(r.get("wrong") for r in given.values() if not r["correct"])
        found[code] = right, None if right else kinds.most_common(1)[0][0]
    return found


def score(items):
    rows, judged = {(r["id"], r["run"]): r for r in read(ANSWERS)}, verdicts()
    mark = {k: judged[code_of(r)] for k, r in rows.items()}
    right = lambda run, some=items: sum(mark[i["id"], run][0] for i in some)
    page = {(i["id"], run): cited(i, rows[i["id"], run]) for i in items for run in RUNS}
    kinds = {k: [i for i in items if i["table"]["kind"] == k] for k in KINDS}

    def changed(before, after, some=items):
        pairs = Counter((mark[i["id"], before][0], mark[i["id"], after][0]) for i in some)
        return pairs[False, True], pairs[True, False]
    print("| 재는 것 | 가1 | 나 | 좋아짐 / 나빠짐 | 가2 | 가1→가2 바뀜 |\n|---|---:|---:|---:|---:|---:|")
    for name, some in (("**완전히 맞은 답** (50)", items), *((f"{KINDS[k]} ({len(v)})", v) for k, v in kinds.items())):
        print(f"| {name} | {right('가1', some)} | {right('나', some)} | {'{} / {}'.format(*changed('가1', '나', some))} | {right('가2', some)} | {'{} / {}'.format(*changed('가1', '가2', some))} |")
    for w in WRONG:
        print(f"| 틀린 답: {w} | " + " | ".join(str(sum(mark[i['id'], run][1] == w for i in items)) if run else "" for run in ("가1", "나", None, "가2", None)) + " |")
    for n, name in enumerate(("**근거로 댄 쪽이 맞음** (두 쪽 이내)", "참고: 정답의 쪽이 들어 있음")):
        print(f"| {name} | " + " | ".join(str(sum(page[i["id"], run][n] for i in items)) if run else "" for run in ("가1", "나", None, "가2", None)) + " |")
    print("| 응답 시간 중앙값(초) | " + " | ".join(f"{statistics.median(rows[i['id'], run]['seconds'] for i in items):.1f}" if run else "" for run in ("가1", "나", None, "가2", None)) + " |")
    better, worse = changed("가1", "나")
    checks = [(f"1. 좋아짐 {better}, 나빠짐 {worse}, p = {sign_test(better, worse):.3f}", better > worse and sign_test(better, worse) < .05),
              (f"2. 평범한 표 {right('가1', kinds['plain'])} → {right('나', kinds['plain'])}", right("나", kinds["plain"]) > right("가1", kinds["plain"]) - 2),
              ("3. 쪽 {} → {}".format(*(sum(page[i["id"], run][0] for i in items) for run in ("가1", "나"))), sum(page[i["id"], "나"][0] - page[i["id"], "가1"][0] for i in items) > -2)]
    print()
    for text, passed in checks:
        print(f"- {text}: {'넘음' if passed else '**못 넘음**'}")
    print("\n**판정:", "나(LH의 표는 HWP)를 팀에 제안한다.**" if all(p for _, p in checks) else "PDF만 쓴다.**")
    print("\n바뀐 문항:", [(i["id"], KINDS[i["table"]["kind"]], "좋아짐" if mark[i["id"], "나"][0] else "나빠짐") for i in items if mark[i["id"], "가1"][0] != mark[i["id"], "나"][0]])


def why(work, items):
    """판정과 상관없다. 근거의 줄을 두 방법이 같게 읽었는지, 그 줄이 든 청크를 찾았는지 센다."""
    from fix_score import norm
    rows, judged = {(r["id"], r["run"]): r for r in read(ANSWERS)}, verdicts()
    text = {name: {c["chunk_id"]: c["text_raw"] for f in (work / side / "chunks" / STRATEGY).glob("*.jsonl") for c in read(f)} for name, side in SIDES.items()}
    right = lambda i, run: judged[code_of(rows[i["id"], run])][0]

    def share(quote, where):
        words = [norm(w) for w in quote.split() if norm(w)]
        return sum(w in norm(where) for w in words) / len(words)

    def nearest(i, side):
        e = i["evidence"][0]
        found = [(share(e["quote"], " ".join(row)), tuple(dict.fromkeys(filter(None, map(norm, row)))))
                 for b in read(FOLDER / f"blocks/{side}/{e['doc_id']}.jsonl") if b["kind"] == "table" and b["keep"]
                 for row, p in zip(b["table"]["rows"], b["table"]["row_pages"]) if e["page"] in pages_of(p)]
        return max(found, key=lambda x: x[0], default=(0, ()))[1]

    same = {i["id"] for i in items if nearest(i, "pdf") == nearest(i, "hwp")}
    flipped = [i["id"] for i in items if right(i, "가1") != right(i, "나")]
    print(f"근거에 가장 가까운 표의 줄이 두 방법에서 같은 문항 {len(same)}, 다른 문항 {[i['id'] for i in items if i['id'] not in same]}")
    print(f"답이 바뀐 문항 {len(flipped)}, 그 가운데 줄이 같은 것 {sum(q in same for q in flipped)}")
    for run in ("가1", "나"):
        seen = Counter()
        for i in items:
            e = i["evidence"][0]
            seen[any(e["page"] in p and share(e["quote"], text[RUNS[run]][c]) >= .95 for c, _, p in rows[i["id"], run]["chunks"]), right(i, run)] += 1
        print(f"{run}: 근거의 줄이 든 청크를 찾음 → 맞음 {seen[True, True]} 틀림 {seen[True, False]}, 못 찾음 → 맞음 {seen[False, True]} 틀림 {seen[False, False]}")
    page = {(i["id"], run): cited(i, rows[i["id"], run])[0] for i in items for run in ("가1", "나")}
    up, down = ([i["id"] for i in items if page[i["id"], a] and not page[i["id"], b]] for a, b in (("나", "가1"), ("가1", "나")))
    print(f"쪽이 좋아진 문항 {len(up)}(줄이 같은 것 {sum(q in same for q in up)}), 나빠진 문항 {len(down)}")
    share_of = Counter(t["kind"] for t in read(FOLDER / "tables.jsonl"))
    for run in ("가1", "나"):
        print(run, "표의 종류별 비율로 다시 셈한 값", f"{sum(n * sum(right(i, run) for i in items if i['table']['kind'] == k) / sum(i['table']['kind'] == k for i in items) for k, n in share_of.items()) / sum(share_of.values()):.0%}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("index", "look", "count", "ask", "blind", "score", "why"))
    parser.add_argument("--work", type=Path, default=Path.home() / ".cache/notice_rag/table_source")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    items = read(ROOT / "eval/table_questions.jsonl")
    if args.step == "index":
        index(args.work)
    elif args.step == "score":
        score(items)
    elif args.step in ("count", "ask"):
        {"count": count, "ask": ask}[args.step](args.work, items, make_client(args.env_file))
    else:
        {"look": look, "blind": blind, "why": why}[args.step](args.work, items)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
