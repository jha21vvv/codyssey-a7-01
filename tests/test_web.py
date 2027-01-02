"""화면 서버의 작은 시험. 가짜 LLM을 든 앱을 바로 부른다. fastapi가 없으면 건너뛴다"""

import json
import re
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
FILES = ROOT / "src" / "notice_rag" / "static"


@unittest.skipUnless(
    find_spec("fastapi") and (find_spec("httpx2") or find_spec("httpx")),
    "fastapi가 없음 (`uv sync`로 설치)",
)
class WebTest(unittest.TestCase):
    def open(self, *answers, client=None):
        from fastapi.testclient import TestClient
        from test_service import fake

        from notice_rag.web import build

        return TestClient(
            build(fake(*answers, client=client)),
            base_url="http://127.0.0.1",
            raise_server_exceptions=False,
        )

    def test_page_and_headers(self):
        web = self.open()
        got = web.get("/")
        self.assertEqual(got.status_code, 200)
        self.assertIn("script-src 'self'", got.headers["content-security-policy"])
        self.assertEqual(
            [
                web.get(f"/static/{n}").status_code
                for n in ("app.js", "app.css", "web.py", "..%2Fweb.py")
            ],
            [200, 200, 404, 404],
        )
        info = web.get("/api/info").json()
        self.assertEqual(
            (info["as_of"], info["held"], info["labels"]["age"]), ("2027-01-01", 13, "나이")
        )

    def test_talk_and_forget(self):
        from test_conversation import SH2, first, written

        web = self.open(first(*SH2, person=[("본인", "age", "29세", "29살")]), written())
        got = web.post(
            "/api/ask",
            json={"question": "29살인데 SH 행복주택 2차 보증금 얼마예요?", "state": None},
        ).json()
        self.assertEqual((got["action"], got["state"]["applicant"][0]["value"]), ("answer", "29세"))
        left = web.post(
            "/api/forget", json={"state": got["state"], "kind": "applicant", "index": 0}
        ).json()["state"]
        self.assertEqual((left["applicant"], left["search"]), ([], got["state"]["search"]))

    def test_source_and_pdf(self):
        web = self.open()
        real = json.loads((ROOT / "eval" / "final_notices.json").read_text(encoding="utf-8"))[
            "final"
        ]["행복주택 (SH)"]
        for path in (
            f"/pdf/{real}",
            f"/pdf/{int(real)}",
            "/pdf/..%2F..%2Feval",
            "/pdf/없음",
            f"/pdf/{real}.pdf",
            f"/pdf/%20{real}",
        ):
            self.assertEqual(web.get(path).status_code, 404, path)
        self.assertEqual(web.get("/pdf/08").headers["content-type"], "application/pdf")
        for path in (
            "/api/source/08/아",
            "/api/source/08/-1",
            "/api/source/08/99999999",
            f"/api/source/{real}/9",
        ):
            self.assertFalse(web.get(path).json()["found"])

    def test_who_may_ask(self):
        web, ask = self.open(), {"question": "안녕", "state": None}
        self.assertEqual(
            web.post("/api/ask", json=ask, headers={"host": "evil.example"}).status_code, 400
        )
        self.assertEqual(
            web.post("/api/ask", json=ask, headers={"origin": "http://evil.example"}).status_code,
            403,
        )
        self.assertEqual(
            web.post(
                "/api/ask", content=json.dumps(ask), headers={"content-type": "text/plain"}
            ).status_code,
            415,
        )
        self.assertEqual(web.get("/docs").status_code, 404)

    def test_odd_body(self):
        web, kind = self.open(), {"content-type": "application/json"}
        self.assertEqual(web.post("/api/ask", content=b"x" * 40_000, headers=kind).status_code, 413)
        for body in (b"", b"[1]", b"{", b"\xff\xfe", b"[" * 20_000):
            self.assertEqual(web.post("/api/ask", content=body, headers=kind).status_code, 400)
        self.assertEqual(web.post("/api/ask", json={}).json()["action"], "error")

    def test_errors_tell_nothing(self):
        class Broken:
            messages = property(lambda self: self)

            def create(self, **_):
                raise RuntimeError("sk-비밀 C:/어딘가/설정.env")

        text = (
            self.open(client=Broken())
            .post("/api/ask", json={"question": "보증금은요?", "state": None})
            .text
        )
        self.assertNotIn("비밀", text)
        self.assertNotIn("어딘가", text)


class FileTest(unittest.TestCase):
    """브라우저 없이 볼 수 있는 것. 라이브러리가 없어도 돈다"""

    def test_text_is_put_as_text(self):
        script = (FILES / "app.js").read_text(encoding="utf-8")
        for danger in (
            "innerHTML =",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
            "new Function",
            "localStorage",
            "sessionStorage",
        ):
            self.assertNotIn(danger, script)

    def test_nothing_is_loaded_from_outside(self):
        for name in ("index.html", "app.css", "app.js"):
            self.assertEqual(
                re.findall(
                    r"(?:src|href)\s*=\s*\"(?:https?:)?//|url\(|@import",
                    (FILES / name).read_text(encoding="utf-8"),
                ),
                [],
                name,
            )
        page = (FILES / "index.html").read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"\son\w+=|<style|style=", page), []
        )  # CSP가 막는 것이라 있으면 돌지 않는다


if __name__ == "__main__":
    unittest.main()
