"""노트북에서 자동 검사 결과와 원본 대조 화면을 보여 준다."""

import html

import pdfplumber
from extract import Table, crossed_cells, missing_chars, pdf_path, target_pages, with_pdfplumber
from IPython.display import HTML, display


class Review:
    def __init__(self, doc_id: str):
        self.doc_id = doc_id
        self.pages = target_pages(doc_id)
        self.pdf = pdfplumber.open(pdf_path(doc_id))
        self.tables: list[Table] = with_pdfplumber(doc_id, self.pages, tuned=True)

    def check(self) -> None:
        """글자가 빠졌거나 두 행이 합쳐진 것으로 의심되는 표를 출력한다."""
        print(f"{self.doc_id}번 {self.pages[0]}~{self.pages[-1]}쪽, 표 {len(self.tables)}개")
        for t in self.tables:
            page = self.pdf.pages[t.page - 1]
            missing, total = missing_chars(page, t.bbox, t.rows)
            crossed = len(crossed_cells(page, t))
            if missing or crossed:
                first = " ".join((t.rows[0][0] or "").split())[:20]
                print(f"  {t.page}쪽 '{first}': 누락 {missing}/{total}, 합쳐진 칸 {crossed}")

    def show(self, *numbers: int) -> None:
        """원본 쪽 이미지 아래에 추출한 표를 보여 준다. `·`는 병합되어 비어 있는 칸이다."""
        for number in numbers:
            display(HTML(f"<h3>{self.doc_id}번 {number}쪽</h3>"))
            display(self.pdf.pages[number - 1].to_image(resolution=100).original)
            for t in self.tables:
                if t.page == number and len(t.rows) > 1:
                    display(HTML(to_html(t)))


def to_html(table: Table) -> str:
    def cell(text: str | None) -> str:
        return "·" if text is None else html.escape(text).replace("\n", "<br>")

    rows = "".join(
        "<tr>" + "".join(f"<td>{cell(c)}</td>" for c in row) + "</tr>" for row in table.rows
    )
    return f"<table border=1>{rows}</table>"
