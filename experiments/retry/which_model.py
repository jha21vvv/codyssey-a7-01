"""저장한 답이 부른 모델의 것인지 입력 토큰으로 가린다. 답을 새로 받지 않는다. 토큰 세기만 부른다.

    python experiments/retry/which_model.py --env-file 설정_파일

API는 어느 때부터 claude-opus-4-8을 불러도 claude-haiku-4-5로 답했다. 모델마다 토큰을 나누는 법이 달라, 같은 입력을 claude-opus-4-8로 센 수와 저장한 입력 토큰이 다르면 다른 모델의 답이다.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from importlib.util import module_from_spec, spec_from_file_location  # noqa: E402

spec = spec_from_file_location("retry_measure", HERE / "measure.py")          # memory 폴더의 measure.py와 이름이 같다
retry = module_from_spec(spec)
spec.loader.exec_module(retry)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from notice_rag.search import Searcher
    given, create = {}, retry.Watch.create

    def keep(self, model, messages, **settings):
        given[retry.key_of(model, settings, messages)] = (messages, settings["output_config"])
        return create(self, model, messages, **settings)
    retry.Watch.create = keep
    client, searcher = retry.Client(), Searcher.load()
    other = {r["key"]: r for r in retry.read(retry.OTHER) if "text" in r}
    client.saved.update(other)                                        # 옮겨 둔 답도 있어야 그 뒤의 입력을 다시 만들 수 있다
    chunks, tools = {c["chunk_id"]: c for c in searcher.bm25.chunks}, {"catalog": retry.Catalog(as_of=retry.AS_OF), "searcher": searcher}
    of = {}
    for item in retry.read(retry.QUESTIONS):
        if item["split"] == "tune":
            of |= {c["key"]: item["id"] for c in retry.run_one(item, client, tools, chunks)["calls"]}
    raw, counts = retry.make_client(args.env_file), {"같음": [], "다름": []}
    for key, (messages, output) in given.items():
        if key in client.mine or key in other:
            row = client.saved[key]
            n = raw.messages.count_tokens(model=retry.MODEL, messages=messages, output_config=output).input_tokens
            counts["같음" if n == row["input_tokens"] else "다름"].append(of.get(key, "?"))
    for name, some in counts.items():
        print(f"{retry.MODEL}로 센 수와 {name}: {len(some)}개 {', '.join(sorted(some))}")


if __name__ == "__main__":
    main()
