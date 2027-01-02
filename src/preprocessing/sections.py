"""글줄을 문단으로 묶고, 글자 크기·굵기·첫 기호로 절 제목을 찾는다."""

import re
from collections import Counter

from .tables import squeeze

BULLET = re.compile(
    r"\s*(?:[•○◦●▪■□◻◎▣▶▷►※☞→➔⇨✔◯￭∙·*‣❍◌-]|[①-⑳㉮-㉻ⓐ-ⓩ⑴-⒇]|\(\d{1,2}\)|\d{1,2}[.)](?!\d)|\d{1,2}-\d{1,2}\.|[가-하][.)]|\[|<|【|《)"
)
SENTENCE_END = re.compile(r"(다|요|오)\.?\)?$|[,:;]$")
FORM_TITLE = re.compile(
    r"(동의서|확인서|신청서|위임장|서약서|각서|신고서|계획서|명세서|증명서|조사서|진술서)(\([^)]*\))?$"
)
APPENDIX = re.compile(r"[\[<(【]?\s*(별표|별첨|붙임|첨부|참고)\s*\d*")
# 같은 크기의 제목에서 어느 쪽이 위인지: `1.` > `3-1.` > `가.` > `■` > `[ ]` > 기호 없음
MARKERS = [
    re.compile(p)
    for p in (
        r"\d{1,2}\s*[.]\s*(?!\d)|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|제\s*\d+\s*[장절]",
        r"\d{1,2}-\d{1,2}",
        r"[가-하]\.",
        r"[■□◻◎▣]",
        r"[▶►]",
        r"[\[<【《]",
        r"▷",
    )
]
SUBNUMBER = re.compile(r"\s*\d{1,2}-\d{1,2}[.\s]\s*[가-힣(]")
SHORT_CIRCLE = re.compile(r"\s*[○◦]\s*[가-힣]")
SOLID = re.compile(r"[■▶►▷]")  # 굵지 않아도 제목으로 쓰이는 기호


def merge_baseline(lines):
    """같은 높이에 나란히 놓인 글줄을 한 줄로 합친다."""
    out, seen = [], []
    for line in sorted(lines, key=lambda l: ((l["bbox"][1] + l["bbox"][3]) / 2, l["bbox"][0])):
        middle = (line["bbox"][1] + line["bbox"][3]) / 2
        if any(
            line["text"] == s["text"]
            and all(abs(a - b) < 2 for a, b in zip(line["bbox"], s["bbox"], strict=False))
            for s in seen[-6:]
        ):
            continue  # 굵게 보이려고 같은 글을 겹쳐 찍은 것
        seen.append(line)
        row = out[-1] if out else None
        same_height = row and abs(middle - row["middle"]) < min(line["size"], row["size"]) * 0.45
        # 큰 제목 옆에 작은 글씨로 붙은 설명은 따로 둔다
        if same_height and max(line["size"], row["size"]) <= min(line["size"], row["size"]) * 1.2:
            row["items"].append(line)
        else:
            out.append({"middle": middle, "size": line["size"], "items": [line]})
    merged = []
    for row in out:
        items = sorted(row["items"], key=lambda l: l["bbox"][0])
        text = items[0]["text"]
        for left, right in zip(items, items[1:], strict=False):
            gap = right["bbox"][0] - left["bbox"][2]
            text += (
                ""
                if text.endswith(" ") or right["text"].startswith(" ") or gap < right["size"] * 0.2
                else " "
            ) + right["text"]
        main = max(items, key=lambda l: len(squeeze(l["text"])))
        merged.append(
            {
                "text": text,
                "size": main["size"],
                "bold": main["bold"],
                "n_items": len(items),
                "bbox": [
                    min(l["bbox"][0] for l in items),
                    min(l["bbox"][1] for l in items),
                    max(l["bbox"][2] for l in items),
                    max(l["bbox"][3] for l in items),
                ],
            }
        )
    return merged


class LineJoiner:
    """줄바꿈으로 끊긴 두 줄을 잇는다.

    대부분의 공고는 줄 끝의 빈칸이 PDF에 남아 있다. 빈칸이 있으면 낱말이 끝난 것이고, 없으면 낱말 가운데서 줄이 바뀐 것이다.
    빈칸을 남기지 않은 공고(25번)는 붙인 낱말이 그 공고의 다른 곳에 나오는지로 가린다.
    """

    def __init__(self, lines, right_margin):
        wrapped = [
            l["text"]
            for l in lines
            if l["bbox"][2] > right_margin and re.search(r"[가-힣]\s?$", l["text"])
        ]
        self.keeps_spaces = (
            len(wrapped) < 8 or sum(t.endswith(" ") for t in wrapped) / len(wrapped) >= 0.3
        )
        self.words = Counter(w for l in lines for w in re.findall(r"[가-힣A-Za-z0-9]+", l["text"]))

    def __call__(self, text, following):
        if text.endswith(" ") or following.startswith(" "):
            return text.rstrip() + " " + following.lstrip()
        if text[-1:] in ".,;:?!":
            return text + " " + following
        if not self.keeps_spaces:
            a, b = (
                re.search(r"[가-힣A-Za-z0-9]*$", text)[0],
                re.match(r"[가-힣A-Za-z0-9]*", following)[0],
            )
            if a and b and not self.words[a + b]:
                return text + " " + following
        return text + following


def _starts_new(text, last):
    if not BULLET.match(text):
        return False
    # `…합니` 다음 줄의 `다.`는 `가. 나. 다.`의 `다.`가 아니다
    return not (
        re.match(r"\s*다\.", text)
        and last
        and re.search(r"[가-힣]$", last["text"])
        and last["text"][-1] in "니한된이있없"
    )


def to_paragraphs(lines, page, attach):
    """한 쪽의 글줄을 문단으로 묶는다. attach는 LineJoiner. 표의 위와 아래는 따로 불러야 한다."""
    rows = merge_baseline(lines)
    right = max((r["bbox"][2] for r in rows), default=0)
    out = []
    for r in rows:
        last = out[-1] if out else None
        joined = (
            last
            and not _starts_new(r["text"], last)
            and abs(last["size"] - r["size"]) <= 0.8
            and last["bold"] == r["bold"]
            and r["bbox"][1] - last["bottom"] < r["size"] * 0.9
            and last["right"] > right - 3 * r["size"]
        )
        # 굵기가 줄 가운데서 바뀌는 문단: 크기가 같고 앞줄이 끝까지 찼으면 이어진 줄이다
        if (
            last
            and not joined
            and not _starts_new(r["text"], last)
            and abs(last["size"] - r["size"]) <= 0.8
            and 0 <= r["bbox"][1] - last["bottom"] + r["size"] * 0.5 < r["size"] * 1.2
            and last["right"] > right - 1.5 * r["size"]
        ):
            joined = True
        # 기호가 달린 항목의 둘째 줄: 기호보다 들여 썼고 앞줄이 문장으로 끝나지 않았다
        if (
            last
            and not joined
            and BULLET.match(last["text"])
            and not BULLET.match(r["text"])
            and abs(last["size"] - r["size"]) <= 0.8
            and r["bbox"][0] > last["x"] + 3
            and r["bbox"][1] - last["bottom"] < r["size"] * 0.9
            and last["right"] > right - 6 * r["size"]
            and not SENTENCE_END.search(last["text"].strip())
        ):
            joined = True
        if joined:
            last["text"] = attach(last["text"], r["text"])
            last["right"], last["bottom"] = r["bbox"][2], r["bbox"][3]
            last["n_lines"] += 1
        else:
            out.append(
                {
                    "page": page,
                    "text": r["text"],
                    "size": r["size"],
                    "bold": r["bold"],
                    "x": r["bbox"][0],
                    "y": r["bbox"][1],
                    "right": r["bbox"][2],
                    "bottom": r["bbox"][3],
                    "n_lines": 1,
                    "n_items": r["n_items"],
                }
            )
    for p in out:
        p["text"] = re.sub(r"[ \t]+", " ", p["text"]).strip()
    return out


def read_toc(lines):
    """목차 쪽이면 [(제목, 쪽)], 아니면 빈 목록. 점선 뒤에 쪽 번호가 오는 줄이 다섯 개 이상이면 목차다."""
    found, dotted = [], 0
    for row in merge_baseline(lines):
        text = row["text"].strip()
        m = re.match(r"(.+?)\s*[.·…‥]{4,}[\s.·…‥]*(\d{1,3})\s*$", text)
        dotted += bool(m)
        m = m or re.match(
            r"(\W?(?:별표|별첨|붙임|\d{1,2}\.).{4,}?)\s+(\d{1,3})$", text
        )  # 제목이 길어 점선이 없는 줄
        if m:
            found.append((m[1].strip(), int(m[2])))
    return found if dotted >= 5 else []


def _marker(text):
    return next((i for i, m in enumerate(MARKERS) if m.match(text)), len(MARKERS))


def _title_key(text):
    """제목을 견줄 때 쓰는 글: 번호와 `별표 1`, 기호를 뺀다."""
    return re.sub(r"[\W_]", "", re.sub(r"^\W*(?:\d{1,2}\.|별표\s*\d*)?", "", squeeze(text)))


def mark_headings(paragraphs, toc):
    """문단마다 heading(제목인지)과 section_path(그 문단이 든 절)를 붙인다.

    제목마다 (크기, 첫 기호) 열쇠를 만들고, 열쇠가 앞선 제목보다 작으면 그 아래로 넣는다.
    """
    if not paragraphs:
        return
    # 본문 크기: 쪽마다 가장 많이 쓴 크기를 뽑고, 가장 많은 쪽에서 나온 것을 쓴다. 뒤에 붙은 서식의 작은 글씨에 끌려가지 않는다.
    by_page = {}
    for p in paragraphs:
        by_page.setdefault(p["page"], Counter())[p["size"]] += len(squeeze(p["text"]))
    body = Counter(c.most_common(1)[0][0] for c in by_page.values()).most_common(1)[0][0]
    toc_keys = {_title_key(t): page for t, page in toc}

    def candidate(p):
        text = p["text"]
        n = len(squeeze(text))
        if (
            not 2 <= n <= 60
            or p["n_lines"] > 2
            or len(re.findall("[가-힣]", text)) < 2
            or SENTENCE_END.search(text)
        ):
            return False
        if re.search(
            r"(귀하|귀중|사장|본부장|공사)$|주택관리번호|www\.|콜센터\s*\d", text
        ) or re.match(r'\W*\d{4}\s*[.년]|[-(*"“]', text):
            return False
        if p["size"] >= body * 1.15 or p["bold"] and p["size"] >= body * 1.05:
            return True
        return p["size"] >= body * 0.95 and (
            p["bold"] and _marker(text) < len(MARKERS) or n <= 40 and bool(SOLID.match(text))
        )

    found = [p for p in paragraphs if candidate(p)]
    # 가장 큰 제목의 크기: 네 쪽 이상에서 쓰인 크기 가운데 가장 큰 것. 표지의 큰 글자는 여기서 빠진다.
    pages = {}
    for p in found:
        pages.setdefault(round(p["size"]), set()).add(p["page"])
    top = max((s for s, v in pages.items() if len(v) >= 4), default=round(body))
    stack, page = [], None
    for i, p in enumerate(paragraphs):
        first_on_page, page = p["page"] != page, p["page"]
        following = paragraphs[i + 1]["text"] if i + 1 < len(paragraphs) else ""
        p["heading"] = False
        key = None
        n = len(squeeze(p["text"]))
        if (
            SUBNUMBER.match(p["text"])
            and n <= 40
            and p["size"] >= body * 1.05
            and not SENTENCE_END.search(p["text"])
        ):
            key = (0.01 - top, 1)  # `4-2 대학생 계층`: 큰 제목 바로 아래
        elif (
            SHORT_CIRCLE.match(p["text"])
            and n <= 10
            and p["size"] >= body * 0.95
            and not re.match(r"\s*[○◦]", following)
        ):
            key = (
                -round(p["size"]),
                len(MARKERS) - 2.5,
            )  # 08번의 `○ 우선공급`: 아래에 `▷ 순위`가 온다
        elif candidate(p):
            size, text, title = round(p["size"]), p["text"], _title_key(p["text"])
            in_toc = any(
                title == k
                or len(k) > 5
                and (title.startswith(k) or k.startswith(title) and len(title) > 5)
                for k in toc_keys
            )
            if (
                in_toc
                and size >= body
                or APPENDIX.match(text)
                and size >= body * 1.05
                or FORM_TITLE.search(text)
                and size >= top - 1
            ):
                key = (-99, 0)
            elif first_on_page and text.startswith("※") and p["size"] >= body * 1.05:
                key = (-98, 0)  # 공고문 뒤에 붙은 별지. 별표 안에 들 수는 있다
            elif size <= top:
                key = (-size, _marker(text))
        if key:
            while stack and stack[-1][0] >= key:
                stack.pop()
            stack.append((key, p["text"]))
            p["heading"] = True
        p["section_path"] = [t for _, t in stack]
