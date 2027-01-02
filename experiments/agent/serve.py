"""대화를 잴 때 붙이는 서버. notice_rag.mcp_server와 같은 서버이고, LLM을 부를 때마다 답한 모델과 쓴 토큰을 적고 한도를 넘으면 더 부르지 않는 것만 다르다.

    python experiments/agent/serve.py          # 환경 변수: NOTICE_RAG_ENV_FILE, NOTICE_RAG_USAGE(토큰을 적을 파일), NOTICE_RAG_TOKEN_LIMIT
"""
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from notice_rag.mcp_server import build  # noqa: E402
from notice_rag.service import Service  # noqa: E402


class Metered:
    """client.messages.create만 흉내 낸다. 남은 한도가 한 번에 쓸 만큼(1만 토큰)보다 적으면 부르지 않는다."""

    def __init__(self, client, path, limit):
        self.client, self.path, self.limit, self.messages = client, Path(path), limit, self

    def spent(self):
        rows = map(json.loads, self.path.read_text(encoding="utf-8").splitlines()) if self.path.exists() else ()
        return sum(r["input"] + r["output"] for r in rows)

    def create(self, **asked):
        if self.spent() + 10_000 > self.limit:
            raise RuntimeError("토큰 한도")
        start = time.perf_counter()
        message = self.client.messages.create(**asked)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"input": message.usage.input_tokens, "output": message.usage.output_tokens, "asked": asked["model"], "model": message.model, "seconds": round(time.perf_counter() - start, 2)}) + "\n")
        return message


if __name__ == "__main__":
    service = Service.load(os.environ["NOTICE_RAG_ENV_FILE"], date(2027, 1, 1))
    service.client = Metered(service.client, os.environ["NOTICE_RAG_USAGE"], int(os.environ["NOTICE_RAG_TOKEN_LIMIT"]))
    service.warm_up()
    build(service).run("stdio")
