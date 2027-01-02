"""문항을 누가 확인했는지 가른다 (D-024). 사람의 확인과 AI의 확인을 같은 것으로 세지 않는다."""

AI = "AI(사람 확인 전)"
KINDS = ("사람", "AI만", "없음")


def checked_kind(item):
    name = (item.get("checked_by") or "").strip()
    return "없음" if not name else "AI만" if name.upper().startswith("AI") else "사람"


def checked_line(items):
    """→ `사람이 확인한 문항 20개, AI만 확인한 문항(사람 확인 전) 60개, 확인하지 않은 문항 0개`"""
    kinds = [checked_kind(i) for i in items]
    return f"사람이 확인한 문항 {kinds.count('사람')}개, AI만 확인한 문항(사람 확인 전) {kinds.count('AI만')}개, 확인하지 않은 문항 {kinds.count('없음')}개"
