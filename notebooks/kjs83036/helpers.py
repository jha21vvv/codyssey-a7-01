"""노트북 여섯 개가 함께 쓰는 함수. 저장된 자료를 읽어 보이기만 한다.

파일을 고치지 않고 LLM을 부르지 않는다.
"""

import contextlib
import hashlib
import html
import importlib.util
import io
import json
import math
import sys
import warnings
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pymupdf
from IPython.display import HTML, Image, Markdown, display

ROOT = Path(__file__).resolve().parents[2]
EXP = ROOT / "experiments"
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
warnings.filterwarnings("ignore", message="IProgress not found")  # 진행 막대가 글로 나올 뿐이다


def read(path):
    """jsonl 한 파일 → 기록의 목록. 경로는 저장소의 뿌리에서 적는다."""
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def notice(doc_id):
    """공고 번호 → 공고의 기본 정보. `path`는 PDF의 자리다."""
    found = next(m for m in read("data/metadata.jsonl") if m["doc_id"] == doc_id)
    return {**found, "path": str(ROOT / "data" / found["file"])}


def load(path):
    """실험 폴더의 코드 하나를 부른다. 그 코드가 같은 폴더의 다른 파일을 부를 수 있게 한다."""
    path = ROOT / path
    spec = importlib.util.spec_from_file_location("_".join(path.parts[-3:])[:-3], path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
    return module


def show_page(doc_id, page, width=700):
    """공고 PDF의 한 쪽을 그림으로 보인다."""
    with pymupdf.open(notice(doc_id)["path"]) as pdf:
        png = pdf[page - 1].get_pixmap(dpi=110).tobytes("png")
    display(Image(png, width=width))


def show_rows(rows, n_head=1, limit=None):
    """PDF에서 뽑은 표(줄의 목록)를 그대로 보인다. 앞의 `n_head`줄은 굵게 적는다."""

    def line(row, tag):
        cells = (html.escape(str(c or "")).replace("\n", "<br>") for c in row)
        return "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"

    some = rows[:limit]
    body = "".join(line(r, "th" if i < n_head else "td") for i, r in enumerate(some))
    rest = f"<p>모두 {len(rows)}줄 가운데 {len(some)}줄</p>" if len(some) < len(rows) else ""
    display(HTML(f"<table>{body}</table>{rest}"))


def show_table(rows, **options):
    """기록의 목록을 표로 보인다. 긴 글은 줄이지 않고 줄을 바꾼다."""
    frame = pd.DataFrame(rows, **options)
    style = frame.style.set_properties(**{"text-align": "left", "white-space": "pre-wrap"})
    style = style.set_table_styles([{"selector": "th", "props": [("text-align", "left")]}])
    display(style.hide(axis="index").format(na_rep="", precision=1))


def show_text(title, text):
    """제목과 긴 글을 보인다."""
    safe = text.replace("~", "\\~")  # `14~17일`이 여럿이면 취소선으로 보인다
    display(Markdown(f"**{title}**\n\n{safe}"))


def show_raw(title, text):
    """LLM에 넘기는 모양 그대로, 꾸미지 않고 보인다."""
    display(HTML(f"<b>{title}</b><pre style='white-space: pre-wrap'>{html.escape(text)}</pre>"))


def show_report(report, *args):
    """화면에 찍는 채점 함수의 결과를 표로 보인다."""
    with contextlib.redirect_stdout(io.StringIO()) as out:
        report(*args)
    lines, table = [], False
    for line in out.getvalue().splitlines():
        if line.startswith("|") != table:
            lines.append("")
            table = not table
        lines += [line] if table else [line, ""]
    display(Markdown("\n".join(lines)))


def at(pages):
    """쪽 번호의 목록 → `2, 3쪽`"""
    return f"{', '.join(map(str, pages))}쪽"


def share(marks):
    """참과 거짓의 목록 → `33/70 (47%)`"""
    marks = list(marks)
    return f"{sum(marks)}/{len(marks)} ({sum(marks) / len(marks):.0%})" if marks else "없음"


def wilson(marks, z=1.959964):
    """참과 거짓의 목록 → 95% 신뢰구간. 문항이 적을수록 넓다."""
    marks = list(marks)
    n, p = len(marks), sum(marks) / len(marks)
    middle = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{middle - half:.0%}~{middle + half:.0%}"


def sign_test(better, worse):
    """좋아진 수와 나빠진 수 → 차이가 우연일 확률(양쪽). 0.05보다 크면 우연일 수 있다고 본다."""
    n = better + worse
    return min(1, 2 * sum(math.comb(n, i) for i in range(min(better, worse) + 1)) / 2**n)


class SavedClient:
    """실험 때 받아 둔 LLM의 답을 돌려준다. API를 부르지 않는다.

    모델, 설정, 넘긴 글이 모두 그때와 같아야 답이 있다. 하나라도 다르면 LookupError를 낸다.
    """

    def __init__(self, path):
        self.saved = {r["key"]: r for r in read(path)}
        self.messages = self
        self.used = []

    def create(self, model, messages, **settings):
        given = json.dumps([model, settings, messages], ensure_ascii=False, sort_keys=True)
        found = self.saved.get(hashlib.sha256(given.encode()).hexdigest()[:16])
        if found is None:
            raise LookupError("넘긴 글이 그때와 달라 저장된 답이 없다")
        self.used.append(found)
        return SimpleNamespace(
            model=found["model"],
            stop_reason=found["stop"],
            content=[SimpleNamespace(type="text", text=found["text"])],
            usage=SimpleNamespace(
                input_tokens=found["input_tokens"], output_tokens=found["output_tokens"]
            ),
        )
