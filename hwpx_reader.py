"""HWPX 공고문을 읽는 완성 함수입니다. 노트북에서는 고치지 않고 가져다 씁니다.

HWPX는 XML 파일 여러 개를 묶은 압축 파일입니다. 표의 칸마다 행 번호, 열 번호,
몇 칸을 합쳤는지가 적혀 있어서 표의 모양을 그대로 되살릴 수 있습니다.

    read_hwpx(path)        문서를 순서대로 읽어 글과 표의 목록으로 돌려줍니다.
    spread_cells(cells)    합쳐진 칸의 값을 그 칸이 차지한 모든 자리에 채웁니다.
    has_header(cells)      머리글이 있는 표로 볼지 정합니다.
    table_to_lines(cells)  표를 '열 이름=값' 줄로 바꿉니다.
"""
import re
import zipfile
from xml.etree import ElementTree


def tag_name(node):
    """'{긴 주소}tbl'처럼 적힌 이름에서 뒤쪽 'tbl'만 꺼냅니다."""
    return node.tag.split("}")[-1]


def read_text(node):
    """글만 모읍니다. 안에 든 표는 따로 읽으므로 건너뜁니다."""
    if tag_name(node) == "tbl":
        return ""
    if tag_name(node) == "t":
        return "".join(node.itertext())
    return "".join(read_text(child) for child in node)


def clean(text):
    """줄마다 이어진 빈칸을 하나로 줄이고 빈 줄을 없앱니다."""
    lines = [re.sub(r"[ \t\u00a0\u3000]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def read_cells(table):
    """표 하나를 칸 목록으로 읽습니다."""
    cells = []
    for row in table:
        if tag_name(row) != "tr":
            continue
        for cell in row:
            if tag_name(cell) != "tc":
                continue
            parts = {tag_name(child): child for child in cell}
            paragraphs = [read_text(paragraph) for paragraph in parts["subList"]]
            cells.append({
                "row": int(parts["cellAddr"].get("rowAddr")),
                "col": int(parts["cellAddr"].get("colAddr")),
                "row_span": int(parts["cellSpan"].get("rowSpan")),
                "col_span": int(parts["cellSpan"].get("colSpan")),
                "text": clean("\n".join(paragraphs)),
            })
    return cells


def read_hwpx(path):
    """문서를 위에서 아래로 읽습니다.

    글은 {"kind": "text", "text": ...}, 표는 {"kind": "table", "cells": [...]}입니다.
    글이 든 칸이 하나뿐인 표는 글상자로 보고 글로 돌려줍니다.
    표 안에 또 표가 있으면 바깥 표 바로 뒤에 따로 넣습니다.
    """
    items = []

    def walk(node, inside_cell=False):
        name = tag_name(node)
        if name == "tbl":
            cells = read_cells(node)
            filled = [cell["text"] for cell in cells if cell["text"]]
            if len(filled) == 1:
                items.append({"kind": "text", "text": filled[0]})
            elif filled:
                items.append({"kind": "table", "cells": cells})
        elif name == "p" and not inside_cell:
            text = clean(read_text(node))
            if text:
                items.append({"kind": "text", "text": text})
        for child in node:
            walk(child, inside_cell or name == "tc")

    with zipfile.ZipFile(path) as package:
        names = [n for n in package.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)]
        for name in sorted(names, key=lambda n: int(re.search(r"\d+", n).group())):
            walk(ElementTree.fromstring(package.read(name)))
    return items


def spread_cells(cells):
    """합쳐진 칸의 값을 그 칸이 차지한 모든 자리에 채운 표(줄의 목록)를 만듭니다."""
    row_count = max(cell["row"] + cell["row_span"] for cell in cells)
    col_count = max(cell["col"] + cell["col_span"] for cell in cells)
    grid = [[""] * col_count for _ in range(row_count)]
    for cell in cells:
        for row in range(cell["row"], cell["row"] + cell["row_span"]):
            for col in range(cell["col"], cell["col"] + cell["col_span"]):
                grid[row][col] = cell["text"]
    return grid


def has_header(cells):
    """머리글이 있는 표로 볼지 정합니다.

    이 공고에서 세 줄, 세 칸보다 작은 표는 머리글이 없는 경우가 많아 제외합니다.
    머리글이 없는 큰 표는 구별하지 못하므로 첫 줄을 열 이름으로 잘못 볼 수 있습니다.
    """
    grid = spread_cells(cells)
    return len(grid) >= 3 and len(grid[0]) >= 3 and cells[0]["row_span"] < len(grid)


def table_to_lines(cells):
    """표를 줄 목록으로 바꿉니다.

    머리글이 있으면 첫 칸의 높이만큼을 머리글로 보고 '열 이름=값'을 ' / '로 잇습니다.
    머리글이 없으면 칸을 ' | '로 잇기만 합니다.
    """
    grid = spread_cells(cells)
    header_height = cells[0]["row_span"]
    if not has_header(cells):
        # 여러 칸을 합친 값이 되풀이되지 않게 같은 값은 한 번만 씁니다
        lines = [" | ".join(dict.fromkeys(value for value in row if value)) for row in grid]
        return [line for line in lines if line]
    names = []
    for col in range(len(grid[0])):
        parts = [grid[row][col] for row in range(header_height)]
        names.append(" ".join(dict.fromkeys(part for part in parts if part)).replace("\n", " "))
    lines = []
    for row in grid[header_height:]:
        pairs = [f"{name}={value}" for name, value in zip(names, row) if value]
        if pairs:
            # 옆으로 합친 칸은 같은 짝이 되풀이되므로 한 번만 씁니다
            lines.append(" / ".join(dict.fromkeys(pairs)).replace("\n", " "))
    return lines
