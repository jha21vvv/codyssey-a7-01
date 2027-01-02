"""질문에서 뽑은 조건으로 공고 고르기. LLM을 부르지 않는다 (D-009).

understand()의 search 조건을 공고의 이름과 공고일(metadata.jsonl), 단지와 자치구(supply.csv), 접수 기간(schedule.csv)에 맞춰 본다.
고른 공고뿐 아니라 무엇으로 보았는지(notes)와 왜 뺐는지(left_out)도 돌려준다. 둘 이상이 남으면 하나로 넘겨짚지 않는다.
"""

import csv
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from notice_rag.held import held_out

ROOT = Path(__file__).resolve().parents[2]
TABLES = ROOT / "data" / "processed" / "tables"
# 되풀이한 공고를 한 줄로 세울 때 쓰는 유형. 앞의 것이 더 좁다
KINDS = (
    "일반주택형 미리내집",
    "미리내집",
    "장기전세주택",
    "신혼희망타운",
    "기숙사형 청년주택",
    "신혼·신생아 매입임대Ⅰ",
    "신혼·신생아 매입임대Ⅱ",
    "신혼·신생아 매입임대",
    "청년 매입임대",
    "매입임대",
    "행복주택",
    "청년안심주택",
)


@lru_cache(maxsize=2**14)
def name_key(name):
    """단지 이름을 견줄 꼴. 공고문의 `스테이온Ⅲ`을 목록은 `스테이온III`으로 적는다"""
    return squeeze(unicodedata.normalize("NFKC", name))


def squeeze(s):
    return re.sub(r"[\sㆍ·,\[\]()*_]", "", s).casefold()


NOT_OPENED = "평가용으로 떼어 둔 공고라 확인하지 않았다"
YEARS_AGO = {"올해": 0, "금년": 0, "작년": 1, "지난해": 1, "전년도": 1, "재작년": 2}
MONTHS_AGO = {
    "이번달": 0,
    "이달": 0,
    "지난달": 1,
    "저번달": 1,
}  # 이달 1일에서 뺄 날의 수. 하루를 빼면 지난달이다


def read_table(name, folder=TABLES):
    with open(Path(folder) / f"{name}.csv", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def kinds_of(title, category):
    """공고 이름 → 질문이 부를 수 있는 유형 이름들. `신혼희망타운 행복주택`은 신혼희망타운이면서 행복주택이다."""
    name = squeeze(title)
    found = {
        kind
        for kind in KINDS
        if squeeze(kind) in name
        and kind not in ("장기전세주택", "신혼·신생아 매입임대Ⅰ", "신혼·신생아 매입임대Ⅱ")
    }
    if category == "매입임대":
        found.add("매입임대")
    if m := re.search(r"신혼신생아매입임대(?:주택)?([ⅰⅱ])", name):
        found.add("신혼·신생아 매입임대" + m[1].upper())
    if (
        "장기전세주택" in name and "미리내집" not in found
    ):  # `장기전세주택2(미리내집)`은 이름만 이어 쓴 다른 유형이다
        found.add("장기전세주택")
    return found


@dataclass(frozen=True)
class Notice:
    doc_id: str
    agency: str
    title: str
    announced: date
    kinds: frozenset
    year: int
    round: str = ""  # `3차`, `상반기`. 회차를 붙이지 않는 공고는 비어 있다
    period: tuple = ()  # 접수를 시작하는 날과 끝나는 날(`2027-01-11`). 목록에 없으면 비어 있다
    url: str = ""  # 공고를 올린 곳. 찾은 글에 답이 없을 때 확인할 곳으로 알려 준다

    @property
    def name(self):
        return f"{self.agency} {self.title}"

    @property
    def series(self):
        return self.agency, next((k for k in KINDS if k in self.kinds), "")


def read_notices(path=ROOT / "data" / "metadata.jsonl"):
    found = {}
    for m in map(json.loads, Path(path).read_text(encoding="utf-8").splitlines()):
        announced = date.fromisoformat(m["announce_date"])
        year = re.search(r"(?<!\d)(?:20)?(2\d)년", m["title"])
        turn = re.search(r"(?<!\d)(\d+)\s*차|(상|하)반기", m["title"])
        found[m["doc_id"]] = Notice(
            m["doc_id"],
            m["agency"],
            m["title"],
            announced,
            frozenset(kinds_of(m["title"], m["category"])),
            2000 + int(year[1]) if year else announced.year,
            (f"{int(turn[1])}차" if turn[1] else f"{turn[2]}반기") if turn else "",
            (m["apply_start"], m["apply_end"])
            if m.get("apply_start") and m.get("apply_end")
            else (),
            m.get("source_url") or "",
        )
    return found


@dataclass
class Choice:
    """공고 하나를 가리키는 조건으로 고른 것. 둘 이상이면 질문만으로는 정해지지 않은 것이다."""

    doc_ids: list
    notes: list = field(default_factory=list)  # 무엇으로 보았는지
    left_out: list = field(default_factory=list)  # [(공고 번호, 까닭)]
    narrowed: bool = True  # 공고를 고르는 조건이 하나라도 있었는지


class Catalog:
    def __init__(
        self, notices=None, supply=None, schedule=None, as_of=None, criteria=None, hide=None
    ):
        """hide는 표를 비울 공고의 번호다. 주지 않으면 held.held_out()이라 떼어 둔 공고의 표는 열 때부터 비어 있다. 명령줄, MCP, 화면이 모두 같다 (D-018)."""
        self.notices = read_notices() if notices is None else notices
        self.as_of = as_of or date.today()
        self.supply, self.schedule, self.criteria = (
            defaultdict(list),
            defaultdict(list),
            defaultdict(list),
        )
        for rows, name, kept in (
            (supply, "supply", self.supply),
            (schedule, "schedule", self.schedule),
            (criteria, "criteria", self.criteria),
        ):
            for row in read_table(name) if rows is None else rows:
                kept[row["doc_id"]].append(row)
        self.hidden = frozenset()
        self.veil(held_out() if hide is None else hide)

    def veil(self, doc_ids):
        """이 공고들의 표를 통째로 비운다. 공고를 고르는 데에도 공고 목록의 이름과 날짜만 쓰인다.

        LLM에 넘기는 글을 막는 것만으로는 모자란다. 그보다 앞서 공고를 고르고 되묻는 코드가 표를 읽으므로, 값이 있으면 `○○구 공고`에 나오는지로 어디의 집인지 드러난다.
        표가 더 생겨도 막히게 이름을 적지 않고 공고 번호로 찾는 표를 모두 비운다."""
        self.hidden |= frozenset(doc_ids)
        for name, table in vars(self).items():
            if name != "notices" and isinstance(table, dict):
                for d in self.hidden & set(table):
                    table[d] = []

    def newest_first(self, doc_ids):
        return sorted(doc_ids, key=lambda d: (self.notices[d].announced, d), reverse=True)

    def choose_all(self, search):
        """understand()의 search → {몇 번째 공고: Choice}. 조건이 하나도 없으면 모든 공고를 1번으로 본다."""
        numbers = sorted({row["notice"] for row in search}) or [1]
        return {
            n: self.choose([(r["field"], r["value"]) for r in search if r["notice"] == n])
            for n in numbers
        }

    def choose(self, conditions):
        """[(필드, 값)] → Choice. 기관·유형·공고한 때·회차는 꼭 맞아야 한다. 단지와 지역은 맞는 공고가 있을 때만 그것으로 좁힌다."""
        said = defaultdict(list)
        for name, value in conditions:
            said[name].append(value)
        picked, notes, left_out = set(self.notices), [], []
        said["announced"] = [self.when(v) for v in said["announced"]]
        if (
            None in said["announced"]
        ):  # `최근`, `얼마 전`. 날짜로 견줄 수 없는 말로 거르면 있는 공고도 없다고 한다
            said["announced"] = [v for v in said["announced"] if v]
            notes.append("공고한 때를 날짜로 알 수 없어 그것으로는 좁히지 않았다")
        for name, match in (
            ("agency", lambda n, v: n.agency == v),
            ("category", lambda n, v: v in n.kinds),
            ("announced", self.announced),
        ):
            if said[name]:
                picked = {d for d in picked if any(match(self.notices[d], v) for v in said[name])}
        for value in said["round"]:
            picked = self.by_round(picked, value, notes, left_out)
        for value in said["status"]:
            picked = self.by_status(picked, value, left_out)
        if said["complex"] and picked:
            hits = {d: sum(self.has_complex(d, v) for v in said["complex"]) for d in picked}
            if max(hits.values()):
                picked = {d for d in picked if hits[d] == max(hits.values())}
                named = {
                    d
                    for d in picked
                    if said["category"] and all(self.in_title(d, v) for v in said["complex"])
                }
                picked = (
                    named or picked
                )  # `봉천 행복주택`은 이름에 봉천이 든 공고다. 집 목록에 봉천이 있는 공고까지 고르게 하지 않는다
            else:
                notes.append(
                    f"`{', '.join(said['complex'])}`을(를) 공고 이름과 임대조건 표에서 찾지 못했다"
                )
        if said["region"] and len(picked) > 1:
            here = {d for d in picked if any(self.has_region(d, v) for v in said["region"])}
            if here:
                region = ", ".join(said["region"])
                left_out += [
                    (
                        d,
                        NOT_OPENED
                        if d in self.hidden
                        else f"임대조건 표에 {region} 집이 없다"
                        if self.supply[d]
                        else f"임대조건 표를 읽지 못해 {region} 집이 있는지 알 수 없다",
                    )
                    for d in self.newest_first(picked - here)
                ]
                picked = here
        used = any(
            said[name]
            for name in ("agency", "category", "announced", "round", "status", "complex", "region")
        )
        self.explain(picked, said, notes)
        return Choice(self.newest_first(picked), notes, left_out, used)

    def when(self, value):
        """공고한 때로 뽑은 말 → `2026`, `2026-12`, `12월`처럼 견줄 수 있는 글. 날짜로 바꿀 수 없으면 None"""
        said = squeeze(value)
        if said in YEARS_AGO:
            return str(self.as_of.year - YEARS_AGO[said])
        if said in MONTHS_AGO:
            return (
                f"{(self.as_of.replace(day=1) - timedelta(days=MONTHS_AGO[said])).isoformat():.7}"
            )
        return value if re.search(r"\d", value) else None

    def announced(self, notice, value):
        """value는 when()이 바꾼 글이다."""
        if m := re.fullmatch(
            r"(\d{1,2})월", value
        ):  # 해를 말하지 않은 달. 두 해에 있으면 둘 다 남는다
            return notice.announced.month == int(m[1])
        if re.fullmatch(r"\d{4}", value):
            return int(value) in (notice.year, notice.announced.year)
        return notice.announced.isoformat().startswith(value)

    def by_round(self, picked, value, notes, left_out):
        """`3차`는 이름에 적힌 그대로. `이전`과 `최근`은 같은 기관과 유형으로 되풀이한 공고 가운데 기준일에 가장 새 것을 기준으로 삼는다."""
        if value not in ("이전", "최근"):
            return {d for d in picked if self.notices[d].round == value}
        series, kept = defaultdict(list), set()
        for d in self.newest_first(picked):
            notice = self.notices[d]
            if notice.announced > self.as_of:
                left_out.append((d, f"기준일 {self.as_of} 뒤에 나온 공고다"))
            elif not notice.round:
                left_out.append((d, f"회차가 없는 공고라 {value} 회차인지 정할 수 없다"))
            else:
                series[notice.series].append(d)
        for (agency, kind), (newest, *older) in series.items():
            if value == "최근":
                kept.add(newest)
                left_out += [(d, "더 새로 나온 회차가 있다") for d in older]
                continue
            kept.update(older)
            left_out.append((newest, "가장 새로 나온 회차라 이전 회차가 아니다"))
            notes.append(
                f"{agency} {kind}은 {self.as_of}까지 나온 것 가운데 {self.turn(newest)}가 가장 새 회차다. 이전 회차로 본 것: {', '.join(map(self.turn, older)) or '자료에 없음'}"
            )
        return kept

    def turn(self, doc_id):
        notice = self.notices[doc_id]
        return f"{notice.year}년 {notice.round}"

    def period(self, doc_id):
        """→ (접수를 시작하는 날, 끝나는 날). 공고 목록의 날짜를 쓰고, 없으면 일정 표에서 찾는다. 둘 다 없으면 None"""
        days = [
            (r["start"], r["end"] or r["start"])
            for r in self.schedule[doc_id]
            if r["event"] == "신청접수" and r["status"] == "ok" and r["start"]
        ]
        return (
            self.notices[doc_id].period or (min(a for a, _ in days), max(b for _, b in days))
            if days or self.notices[doc_id].period
            else None
        )

    def progress(self, doc_id):
        """기준일의 접수 상태 → `접수 예정`, `접수 중`, `접수 끝남`. 접수 기간을 모르면 빈 글"""
        now = self.as_of.isoformat()
        first, last = self.period(doc_id) or ("", "")
        return (
            ""
            if not first
            else "접수 예정"
            if now < first
            else "접수 중"
            if now <= last
            else "접수 끝남"
        )

    def still_ahead(self, doc_id, event):
        """일정 표에 그 일(`당첨자 발표`)이 기준일이나 그 뒤로 남아 있는지"""
        return any(
            r["event"] == event
            and r["status"] == "ok"
            and (r["end"] or r["start"]) >= self.as_of.isoformat()
            for r in self.schedule[doc_id]
        )

    def by_status(self, picked, value, left_out):
        left_out += [
            (d, "일정 표에 접수 기간이 없어 접수 상태를 알 수 없다")
            for d in self.newest_first(picked)
            if not self.progress(d)
        ]
        return {d for d in picked if self.progress(d) == value}

    def in_title(self, doc_id, name):
        """공고 이름은 낱말마다 본다. `금천 산단`은 `서울금천 행복주택(산업단지형)`이다."""
        return titled(self.notices[doc_id], name)

    def has_complex(self, doc_id, name):
        return self.in_title(doc_id, name) or any(at_complex(r, name) for r in self.supply[doc_id])

    def has_region(self, doc_id, region):
        """임대조건 표의 주소로 본다. 표가 없는 공고는 이름에서 찾는다(`관악구`는 `서울관악봉천`)."""
        if self.supply[doc_id]:
            return any(in_region(r, region) for r in self.supply[doc_id])
        name = squeeze(re.sub(r"^서울(특별시|시)?\s*", "", region.strip()))
        return (name[:-1] if name.endswith("구") and len(name) > 2 else name) in squeeze(
            self.notices[doc_id].title
        )

    def explain(self, picked, said, notes):
        """남은 공고가 둘 이상일 때, 질문이 말하지 않아 갈린 것을 적는다."""
        rounds = {v for v in said["round"] if v not in ("이전", "최근")}
        years = sorted({self.notices[d].year for d in picked})
        if rounds and len(years) > 1:
            notes.append(
                f"`{', '.join(sorted(rounds))}`이(가) {'년과 '.join(map(str, years))}년에 모두 있어 어느 해인지 정해지지 않는다"
            )
        agencies = sorted({self.notices[d].agency for d in picked})
        if len(agencies) > 1 and not said["agency"]:
            notes.append(f"기관을 말하지 않아 {'와 '.join(agencies)}를 모두 보았다")


def titled(notice, name):
    title, words = (
        squeeze(notice.title),
        [squeeze(w).replace("산단", "산업단지") for w in name.split()],
    )
    return bool(words) and all(w in title for w in words) or numbered(name, title)


def numbered(name, text):
    """`번동3단지`가 `서울번동3`을 부른 것인지. 공고 이름에만 쓴다. 표의 단지 이름에는 `신내3-4`, `강일2지구`처럼 단지 번호가 아닌 숫자가 많다"""
    m = re.fullmatch(r"(.*[가-힣])(\d+)단지", squeeze(name))
    return bool(m) and bool(re.search(re.escape(m[1] + m[2]) + r"(?![\d차])", text))


def at_complex(row, name):
    """임대조건 표의 줄이 그 단지의 것인지. 표는 `천왕이펜하우스7단지`를 `천왕이펜하우스 7`로 적기도 한다. `신내3-4`나 `강일2지구`에 걸리지 않게 이름이 그 번호로 끝날 때만 같다"""
    said, here = name_key(name), name_key(row["complex_name"])
    # 공고문은 이름이 같은 두 건물을 `신우드림빌[천호동]`으로 가르고 이름이 없으면 `명칭없음`이라고 적는다. 첨부 목록에는 그 말이 없다
    if row.get("source_file"):
        if said == "명칭없음" and not here:
            return True
        if m := re.fullmatch(r"(.+)\[([가-힣\d]+동)\]", name.strip()):
            return name_key(m[1]) in here and m[2] in row["address"]
    return (
        said in here
        or bool(re.search(r"[가-힣]\d+단지$", said))
        and here.endswith(said[:-2])
        or in_bundle(said, re.sub(r"\s", "", row["complex_name"]))
    )


BUNDLE = re.compile(
    r"([가-힣]+)(\d+(?:~\d+)?(?:,\d+(?:~\d+)?)*)단지"
)  # `강일리버파크2,9,10단지`, `천왕이펜하우스3~6단지`


def in_bundle(said, here):
    """여러 단지를 한 칸에 묶어 적은 줄에 그 단지가 드는지. 장기전세의 표가 이렇게 적는다. here는 쉼표를 남긴 이름이다."""
    one = re.fullmatch(r"(.*[가-힣])(\d+)단지", said)

    def ranges(text):
        return ([int(n) for n in part.split("~")] for part in text.split(","))

    return bool(one) and any(
        m[1].endswith(one[1]) and any(r[0] <= int(one[2]) <= r[-1] for r in ranges(m[2]))
        for m in BUNDLE.finditer(here)
    )


DISTRICTS = frozenset(
    "강남구 강동구 강북구 강서구 관악구 광진구 구로구 금천구 노원구 도봉구 동대문구 동작구 마포구 서대문구 서초구 성동구 성북구 송파구 양천구 영등포구 용산구 은평구 종로구 중구 중랑구".split()
)
GU_LIKE_DONG = ("강동", "성동")  # 동의 이름처럼 끝나지만 자치구를 줄인 말이다


def in_region(row, region):
    """`강남구`는 자치구가 같아야 하고 `강남`은 강남구로 본다. `중구`가 `중랑구`에 걸리지 않게 앞 글자만으로 견주지 않는다.

    `목동`은 `면목동`이나 `목동로`에 걸리지 않게 앞뒤에 다른 한글이 없을 때만 맞다. 주소가 빈 집은 단지 이름의 첫머리(`공덕동 크로시티`)에서 본다."""
    region = re.sub(r"^서울(특별시|시)?\s*", "", region.strip())
    if not region:
        return True
    if region.endswith("동") and region not in GU_LIKE_DONG:
        name = r"(?<![가-힣])" + r"\s*".join(map(re.escape, squeeze(region)))
        return bool(
            re.search(name + r"(?![가-힣])", row["address"])
            if row["address"]
            else re.search(name, row["complex_name"])
        )
    if (
        region + "구" in DISTRICTS and row["district"]
    ):  # `성동`은 삼성동이 아니고 `강남`은 서초구의 강남대로가 아니다
        return row["district"] == region + "구"
    return row["district"] in (region, region + "구") or (
        not region.endswith("구") and squeeze(region) in squeeze(row["address"])
    )
