"""한 쪽짜리 화면. 답은 service.Service가 만들고, 여기서는 HTTP로 주고받기만 한다.

    python -m notice_rag.web --env-file 저장소_밖의_설정_파일          # 빈 포트를 골라 주소를 알려 준다. 정하려면 --port

- 이 PC에서만 열린다(127.0.0.1). 다른 이름으로 들어온 요청과 다른 사이트가 보낸 요청은 받지 않는다. 받으면 남의 화면이 이 PC의 키로 물을 수 있다.
- 대화와 조건을 저장하지 않는다. 상태는 브라우저가 들고 있다가 물을 때마다 보낸다 (D-010).
- 사용자의 말과 조건, 찾은 근거가 외부 LLM으로 나간다. 화면의 맨 위에 적어 둔다.
"""

import argparse
import json
import os
import socket
from datetime import date
from pathlib import Path

from notice_rag.service import (
    LABELS,
    NOTICE_LINE,
    QUESTION_LIMIT,
    Service,
    blocked,
    details,
    forget,
    pdf_path,
    tell,
)

HOST = "127.0.0.1"
FILES = Path(__file__).with_name("static")
BODY_LIMIT = (
    32_768  # 상태는 2KB, 물음은 1,000자를 넘지 않는다. 받은 상태가 커도 이 안이면 memory가 줄인다
)
# 화면에서는 뽑을 때의 설명보다 짧은 이름을 쓴다
SHORT = {
    **LABELS,
    "category": "유형",
    "complex": "단지",
    "region": "지역",
    "housing_type": "주택형·넓이",
    "deposit_max": "보증금 한도",
    "rent_max": "월 임대료 한도",
    "housing": "집",
    "residence": "사는 곳",
    "group": "계층",
    "rank": "순위",
    "married_for": "혼인 기간",
    "child_age": "자녀 나이",
    "head": "세대주 여부",
}
HEADERS = {
    # 글이 HTML로 읽히는 일이 있어도 스크립트가 돌거나 밖으로 나가지 못하게 한다. 화면의 스크립트와 모양은 모두 파일에 있다
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def build(service):
    """Service → 웹 앱. 시험에서는 가짜 Service를 넣는다."""
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, JSONResponse
    from starlette.concurrency import run_in_threadpool
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])

    def failed(status, message):
        return JSONResponse({"message": message}, status)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != f"http://{request.headers.get('host')}":
            response = failed(403, "이 화면에서 보낸 요청이 아닙니다.")
        else:
            try:
                response = await call_next(request)
            except Exception as error:  # 까닭은 화면에 내보내지 않는다
                tell(error, "요청을 처리하지 못함")
                response = failed(500, "처리하지 못했습니다. 다시 시도해 주세요.")
        response.headers.update({k: v for k, v in HEADERS.items() if k not in response.headers})
        return response

    async def read(request):
        """→ (받은 사전, 오류). JSON이라고 밝힌 것만 받는다. 다른 사이트의 단순한 폼은 이 이름을 붙이지 못한다."""
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return None, failed(415, "JSON만 받습니다.")
        body = b""
        async for part in request.stream():
            body += part
            if len(body) > BODY_LIMIT:
                return None, failed(413, "보낸 글이 너무 깁니다.")
        try:
            found = json.loads(body)
        except (ValueError, RecursionError):
            found = None
        return (
            (found, None)
            if isinstance(found, dict)
            else (None, failed(400, "읽을 수 없는 요청입니다."))
        )

    @app.get("/")
    async def page():
        return FileResponse(FILES / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/static/{name}")
    async def static(name: str):
        kinds = {"app.js": "text/javascript; charset=utf-8", "app.css": "text/css; charset=utf-8"}
        return (
            FileResponse(FILES / name, media_type=kinds[name])
            if name in kinds
            else failed(404, "없는 파일입니다.")
        )

    @app.get("/api/info")
    async def info():
        return {
            "as_of": service.today(),
            "notices": len(service.catalog.notices),
            "held": len(blocked()),
            "labels": SHORT,
            "limit": QUESTION_LIMIT,
            "notice": NOTICE_LINE,
        }

    @app.post("/api/ask")
    async def ask(request: Request):
        asked, wrong = await read(request)
        return wrong or JSONResponse(
            await run_in_threadpool(service.ask, asked.get("question"), asked.get("state"))
        )

    @app.post("/api/forget")
    async def forget_one(request: Request):
        asked, wrong = await read(request)
        return wrong or JSONResponse(
            {
                "state": forget(
                    asked.get("state"), asked.get("kind"), asked.get("index"), service.catalog
                )
            }
        )

    @app.get("/api/source/{doc_id}/{page}")
    async def source(doc_id: str, page: str):
        found = await run_in_threadpool(
            service.source, doc_id, int(page) if page.isdecimal() and len(page) < 6 else 0
        )
        return JSONResponse({**found, "pdf": bool(pdf_path(found["doc_id"]))})

    @app.get("/pdf/{doc_id}")
    async def pdf(doc_id: str):
        path = pdf_path(doc_id)
        return (
            FileResponse(
                path,
                media_type="application/pdf",
                filename=f"{doc_id}.pdf",
                content_disposition_type="inline",
            )
            if path
            else failed(404, "보일 수 있는 PDF가 없습니다.")
        )

    return app


def main():
    import uvicorn

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--env-file", type=Path, default=os.environ.get("NOTICE_RAG_ENV_FILE"))
    parser.add_argument(
        "--as-of", type=date.fromisoformat, help="기준일. 접수가 끝났는지를 정한다. 기본은 오늘"
    )
    parser.add_argument("--port", type=int, default=0, help="기본은 비어 있는 포트")
    args = parser.parse_args()
    sock = socket.socket()
    sock.bind((HOST, args.port))  # 쓰고 있는 포트면 모델을 읽기 전에 여기서 멈춘다
    service = Service.load(args.env_file, args.as_of)
    details()
    service.warm_up()
    print(
        f"http://{HOST}:{sock.getsockname()[1]} 에서 열렸습니다. 끝내려면 Ctrl+C를 누르세요.",
        flush=True,
    )
    uvicorn.Server(uvicorn.Config(build(service), log_level="warning", server_header=False)).run(
        sockets=[sock]
    )


if __name__ == "__main__":
    from notice_rag.held import open_up

    open_up()
    main()
