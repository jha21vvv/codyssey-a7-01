"""노트북들이 함께 쓰는 준비 코드입니다.

여기에는 폴더 위치, 파일 읽고 쓰기, 로컬 LLM 켜고 끄기만 둡니다.
RAG의 핵심(자르기, 벡터 만들기, 검색, 프롬프트, 모델 부르기)은 노트북에 보이게 씁니다.

노트북에서는 이 파일을 가장 먼저 불러옵니다(import helpers).
"""
import atexit
import json
import os
import subprocess
import sys
import time
import warnings
from pathlib import Path

import truststore

# 백신이 HTTPS 인증서를 바꿔 끼우는 PC에서도 접속되게 Windows의 인증서 목록을 씁니다.
# requests보다 먼저 켜야 해서 이 파일을 가장 먼저 불러옵니다.
truststore.inject_into_ssl()

# 모델을 불러올 때 나오는 진행 막대와 안내 글을 줄입니다. 오류는 그대로 보입니다.
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
warnings.filterwarnings("ignore", message="IProgress not found")

import requests  # noqa: E402  (truststore를 켠 뒤에 불러와야 합니다)

# ── 폴더 위치 ─────────────────────────────────────────────
# 저장소 쪽: 노트북, 질문지, 결과 CSV만 둡니다.
PROJECT_DIR = Path(__file__).resolve().parent
EVAL_DIR = PROJECT_DIR / "eval"
RESULTS_DIR = PROJECT_DIR / "results"

# 데이터 쪽: 원본, 추출한 글, 벡터를 둡니다.
# 저장소 경로에 한글이 있으면 FAISS 저장이 실패하므로 영문 경로를 씁니다.
DATA_DIR = Path(os.getenv("RAG_DATA_DIR") or Path.home() / "Documents/Codex/a7-1-rag-practice/data")
RAW_DIR = DATA_DIR / "raw"
WEB_DIR = DATA_DIR / "web"
PDF_PATH = RAW_DIR / "notice.pdf"
HWPX_PATH = RAW_DIR / "notice.hwpx"

for folder in (EVAL_DIR, RESULTS_DIR, RAW_DIR, WEB_DIR):
    folder.mkdir(parents=True, exist_ok=True)


# ── 파일 읽고 쓰기 ────────────────────────────────────────
def find_env_file():
    """이 폴더에서 위로 올라가며 .env를 찾습니다. 없으면 None입니다."""
    for folder in (PROJECT_DIR, *PROJECT_DIR.parents):
        if (folder / ".env").is_file():
            return folder / ".env"
    return None


def require(path, made_by):
    """앞 노트북이 만든 파일이 있는지 봅니다. 없으면 무엇을 먼저 할지 알려 줍니다."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{path.name} 파일이 없습니다. 먼저 {made_by}을(를) 처음부터 끝까지 실행하세요.")
    return path


def write_jsonl(path, records):
    """한 줄에 기록 하나씩 JSON으로 저장합니다."""
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        for record in records:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path):
    """write_jsonl로 저장한 파일을 목록으로 읽습니다."""
    with open(path, encoding="utf-8") as file:
        return [json.loads(line) for line in file]


# ── 로컬 LLM 켜고 끄기 (04~06번에서 씁니다) ───────────────
LLM_PORT = 8137
LLM_BASE_URL = os.getenv("LLM_BASE_URL") or f"http://127.0.0.1:{LLM_PORT}/v1"
LLM_MODEL_NAME = os.getenv("LLM_MODEL_NAME") or "qwen3.5-4b"
LLAMA_SERVER = Path(os.getenv("LLAMA_SERVER") or
                    Path.home() / "Documents/Codex/A7-1/cache/llama.cpp-b13509/bin/llama-server.exe")
LLAMA_MODEL = Path(os.getenv("LLAMA_MODEL") or
                   Path.home() / "Documents/Codex/A7-1/data/models/qwen3.5-4b-gguf-e87f1764/Qwen3.5-4B-Q8_0.gguf")
_server = None  # 이 노트북이 켠 서버만 기억합니다


def llm_is_ready():
    """서버가 요청을 받을 준비가 됐는지 봅니다."""
    try:
        return requests.get(f"http://127.0.0.1:{LLM_PORT}/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


def start_llm(wait_seconds=300):
    """로컬 LLM 서버를 켜고 준비될 때까지 기다립니다. 이미 켜져 있으면 그대로 씁니다.

    보통 10초 안팎이지만, PC를 켠 뒤 처음이거나 다른 작업이 많으면 2분쯤 걸리기도 합니다.
    """
    global _server
    if os.getenv("LLM_BASE_URL"):
        print("환경변수 LLM_BASE_URL의 서버를 씁니다. 로컬 서버는 켜지 않습니다.")
        return
    if llm_is_ready():
        print("이미 켜져 있는 LLM 서버를 씁니다.")
        return
    for path in (LLAMA_SERVER, LLAMA_MODEL):
        if not path.exists():
            raise FileNotFoundError(f"{path.name}을(를) 찾지 못했습니다. 환경변수 LLAMA_SERVER, LLAMA_MODEL로 위치를 알려 주세요.")
    command = [str(LLAMA_SERVER), "-m", str(LLAMA_MODEL), "--host", "127.0.0.1", "--port", str(LLM_PORT),
               "-ngl", "99", "-c", "8192", "-np", "1", "--jinja", "--no-webui",
               # 지난 질문을 PC 메모리에 쌓아 두는 기능을 끕니다. 켜 두면 질문마다 약 0.2GB씩 늘어납니다.
               "--cache-ram", "0"]
    log_path = DATA_DIR / "llama-server.log"
    no_window = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    with open(log_path, "wb") as log:
        _server = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, creationflags=no_window)
    started = time.time()
    while time.time() - started < wait_seconds:
        if llm_is_ready():
            print(f"LLM 서버를 켰습니다({time.time() - started:.0f}초).")
            return
        if _server.poll() is not None:
            _server = None
            raise RuntimeError(f"LLM 서버가 켜지지 않았습니다. 기록을 확인하세요: {log_path}")
        time.sleep(0.5)
    stop_llm()
    raise TimeoutError(f"{wait_seconds}초 안에 LLM 서버가 준비되지 않았습니다. 기록을 확인하세요: {log_path}")


def stop_llm():
    """이 노트북이 켠 서버만 끕니다."""
    global _server
    if _server is None:
        return
    _server.terminate()
    _server.wait(timeout=20)
    _server = None
    print("LLM 서버를 껐습니다.")


# 노트북을 닫거나 커널을 다시 켤 때 서버가 남지 않게 합니다.
atexit.register(stop_llm)
