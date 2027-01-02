"""고치기 전(b16cd56)의 답이 부른 모델의 것인지 가린다. 까닭은 which_model.py와 같다. 답을 새로 받지 않는다.

    python experiments/retry/which_model_before.py . 옛_코드의_폴더 설정_파일

옛 코드의 폴더는 저장소 밖에 만든다: `git archive b16cd56 src eval data experiments/memory experiments/asking experiments/understanding`를 풀고, `data/processed`의 chunks/S3과 vectors/S3을 복사하고, `git show c5c6d05:experiments/retry/measure.py`를 measure_old.py로 둔다.
"""
import sys, json, shutil
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
REPO, OLD, ENV = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.stdout.reconfigure(encoding="utf-8")
(OLD / "experiments/retry").mkdir(parents=True, exist_ok=True)
shutil.copy(OLD / "measure_old.py", OLD / "experiments/retry/measure.py"); shutil.copy(REPO / "experiments/retry/calls.jsonl", OLD / "experiments/retry/calls.jsonl")
sys.path.insert(0, str(OLD / "src"))
spec = spec_from_file_location("retry_old", OLD / "experiments/retry/measure.py"); M = module_from_spec(spec); spec.loader.exec_module(M)
import notice_rag
print("옛 코드로 돎:", Path(notice_rag.__file__).resolve().is_relative_to(OLD.resolve()))
from notice_rag.search import Searcher
raw, mine, seen, create = M.make_client(ENV), {r["key"] for r in M.read(M.CALLS)}, {}, M.Watch.create
def keep(self, model, messages, **settings):
    k = M.key_of(model, settings, messages)
    if k in mine:
        seen[k] = raw.messages.count_tokens(model=model, messages=messages, output_config=settings["output_config"]).input_tokens
    return create(self, model, messages, **settings)
M.Watch.create = keep
c, s = M.Client(), Searcher.load(); s.search("준비", 1)
chunks, tools = {x["chunk_id"]: x for x in s.bm25.chunks}, {"catalog": M.Catalog(as_of=M.AS_OF), "searcher": s}
n = [M.run_one(q, c, tools, chunks) for q in M.read(M.QUESTIONS) if q["split"] == "tune"]
print("멈춘 것", [r["id"] for r in n if "error" in r])
same = sum(seen[k] == c.saved[k]["input_tokens"] for k in seen)
print(f"고치기 전의 답 {len(seen)}개 가운데 {M.MODEL}로 센 수와 같음 {same}개, 다름 {len(seen) - same}개")
