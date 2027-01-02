"""MCP 서버의 작은 시험. 가짜 LLM을 든 서버를 따로 띄우고 진짜 MCP 클라이언트로 부른다. mcp가 없으면 건너뛴다"""

import asyncio
import json
import os
import subprocess
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
HAS_MCP = find_spec("mcp") is not None
ENV = {"PYTHONDONTWRITEBYTECODE": "1"}


def serve():
    """시험할 때만 띄우는 서버. 답은 `SH 행복주택 2차 보증금`에 맞춰 두었다."""
    from test_conversation import SH2, first, later, written
    from test_service import fake

    from notice_rag.mcp_server import build

    print("표준 출력에 찍힌 글", file=sys.stderr)
    build(
        fake(
            first(*SH2),
            written("1,000만 원입니다."),
            later(question="SH 행복주택 2차 임대료는 얼마인가요?"),
            written("10만 원입니다."),
        )
    ).run("stdio")


@unittest.skipUnless(HAS_MCP, "mcp가 없음 (`uv sync`로 설치)")
class ServerTest(unittest.TestCase):
    def talk(self, steps):
        from mcp import Client, StdioServerParameters

        async def run():
            async with Client(
                StdioServerParameters(command=sys.executable, args=[__file__, "serve"], env=ENV)
            ) as client:
                return await steps(client)

        return asyncio.run(run())

    def test_tools_and_calls(self):
        async def steps(client):
            tools = {t.name: t for t in (await client.list_tools()).tools}
            one = await client.call_tool(
                "ask_notice", {"question": "SH 행복주택 2차 보증금 얼마예요?"}
            )
            state = json.loads(one.content[0].text)["state"]
            two = await client.call_tool("ask_notice", {"question": "월세는요?", "state": state})
            return client.instructions, tools, one, two

        instructions, tools, one, two = self.talk(steps)
        self.assertEqual(set(tools), {"ask_notice", "find_notices", "get_source"})
        for word in (
            "고치지",
            "sources",
            "그대로 묻고",
        ):  # 에이전트가 지킬 것은 도구의 설명에만 있다
            self.assertIn(word, tools["ask_notice"].description + instructions)
        self.assertEqual(json.loads(one.content[0].text)["sources"][0]["doc_id"], "93")
        self.assertIn(
            "1,000만 원", one.content[0].text
        )  # 한글이 \\u로 바뀌면 에이전트가 읽을 글이 여섯 배로 는다
        self.assertEqual(json.loads(two.content[0].text)["state"]["focus_doc_ids"], ["93"])

    def test_odd_input_does_not_stop_the_server(self):
        async def steps(client):
            for name, asked in (
                ("ask_notice", {}),
                ("ask_notice", {"question": 5}),
                ("ask_notice", {"question": "가" * 50_000}),
                ("ask_notice", {"question": "", "state": "[" * 9000}),
                ("get_source", {"doc_id": "02", "page": 5}),
                ("get_source", {"doc_id": "../../x", "page": -1}),
                ("get_source", {"doc_id": "08", "page": "열"}),
                ("find_notices", {"agency": "GH"}),
                ("find_notices", {"region": "가" * 999}),
                ("없는 도구", {}),
            ):
                try:
                    got = await client.call_tool(name, asked)
                    self.assertNotIn(str(ROOT), got.content[0].text)
                    self.assertNotIn("만 원", got.content[0].text)
                except Exception as error:
                    self.assertNotIn(str(ROOT), str(error))
            return await client.call_tool("get_source", {"doc_id": "08", "page": 22})

        self.assertFalse(self.talk(steps).is_error)

    def test_stdout_has_only_the_protocol(self):
        """서버가 찍는 다른 글이 표준 출력에 섞이면 연결이 끊긴다"""
        hello = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        }
        rows = [
            hello,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            "이것은 JSON이 아니다",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        text = "\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n"
        with subprocess.Popen(
            [sys.executable, __file__, "serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            env=os.environ | ENV,
        ) as process:
            process.stdin.write(text)
            process.stdin.flush()
            lines = []
            while not any(r.get("id") == 2 for r in lines):
                lines.append(json.loads(process.stdout.readline()))
            process.stdin.close()
            lines += map(json.loads, process.stdout)
        self.assertTrue(all(r["jsonrpc"] == "2.0" for r in lines))


if __name__ == "__main__":
    serve() if sys.argv[1:] == ["serve"] else unittest.main()
