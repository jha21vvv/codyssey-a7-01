"""MCP와 화면이 함께 쓰는 얇은 층. 답은 conversation.take_turn 하나가 만들고, 여기서는 받은 것을 검사하고 돌려줄 것만 고른다.

- 상태를 저장하지 않는다. 부르는 쪽이 들고 있다가 다음 말과 함께 되돌려 준다 (D-010).
- 어떤 입력이 와도 오류를 던지지 않고 까닭을 적은 결과를 돌려준다. 오류의 내용에는 키나 파일의 자리가 섞일 수 있어 밖으로 내보내지 않는다.
- 평가용으로 떼어 둔 공고는 답, 찾기, 원문 보기에서 모두 막는다. 막을 번호는 blocked() 하나에서만 정한다 (D-018).
"""

import contextlib
import json
import os
import re
import sys
import threading
import traceback
from collections import defaultdict
from datetime import date
from functools import lru_cache
from pathlib import Path

from notice_rag.answering import same_model
from notice_rag.asking import (
    ASKED_AS,
    FAMILY_GROUPS,
    FOR_FAMILY,
    FOR_YOUTH,
    YOUTH_GROUPS,
    for_groups,
    live_first,
    read_person,
)
from notice_rag.conversation import HIDDEN, take_turn
from notice_rag.held import held_out
from notice_rag.lookup import DOWN, GROUP_WORDS, UP, filters, planned_note, spread, supply_section
from notice_rag.memory import NAMES, read_state
from notice_rag.notices import ROOT, Catalog, squeeze
from notice_rag.understand import APPLICANT, SEARCH, normalize
from notice_rag.values import amounts
from preprocessing.chunking import block_lines, head_lines, load_blocks

QUESTION_LIMIT, VALUE_LIMIT, PAGE_LIMIT, MOST = (
    1000,
    40,
    12_000,
    20,
)  # 물음과 찾는 조건의 글자 수, 한 쪽에서 보일 글자 수, 한 번에 보일 공고의 수
NOTICE_LINE = (
    "공고문을 AI가 읽고 쓴 답이며 공식 판정이 아닙니다. 신청하기 전에 공고문을 확인해 주세요."
)
FAILED = "지금은 답을 만들지 못했습니다. 잠시 뒤에 다시 물어 주세요."
OTHER_MODEL = (
    "정해 둔 것과 다른 AI 모델이 답해 그 답을 쓰지 않았습니다. 잠시 뒤에 다시 물어 주세요."
)
ABOUT_NOTICE = (
    "agency",
    "category",
    "announced",
    "round",
    "status",
)  # 공고를 가리키는 조건. 나머지는 그 안의 집을 가리킨다
LABELS = {name: words[0] for name, words in (SEARCH | APPLICANT).items()}
UNITS = {
    "명": "사람",
    "인": "사람",
    "식": "사람",
    "세": "나이",
    "살": "나이",
    "차": "회차",
    "순": "순위",
    "년": "해",
    "월": "달",
    "단": "단지",
    "형": "넓이",
    "타": "넓이",
    "㎡": "넓이",
}  # 수 바로 뒤의 글자 → 무엇의 수인지


def blocked():
    """→ 막을 공고의 번호. MCP와 화면의 모든 길이 이것을 부른다."""
    return frozenset(held_out())


def tell(error, doing):
    """까닭의 글에는 키나 파일의 자리가 섞일 수 있어, 종류와 난 자리만 표준 오류에 남긴다."""
    where = traceback.extract_tb(error.__traceback__)[-1]
    print(
        f"{doing}: {type(error).__name__} ({Path(where.filename).name} {where.lineno}줄)",
        file=sys.stderr,
    )


def tidy_text(value, limit):
    """→ 보이는 글자와 줄바꿈만 남긴 글. 글이 아니거나 비었거나 너무 길면 None"""
    if not isinstance(value, str):
        return None
    clean = "".join(c for c in value if c.isprintable() or c == "\n").strip()
    return clean if clean and len(clean) <= limit else None


@lru_cache(1)
def details():
    """공고 번호 → 공고 목록의 줄(쪽 수, PDF의 자리). 올린 곳은 Notice.url을 쓴다"""
    rows = map(
        json.loads, (ROOT / "data" / "metadata.jsonl").read_text(encoding="utf-8").splitlines()
    )
    return {r["doc_id"]: r for r in rows}


@lru_cache(64)
def page_texts(doc_id):
    """공고 하나 → {쪽: 글}. 뽑아 둔 블록에서 목차와 머리글을 뺀 것이다. 앞쪽에서 이어진 표에는 열 이름을 되풀이한다."""
    pages = defaultdict(list)
    for block in load_blocks(doc_id):
        if not block["keep"]:
            continue
        lines, by_page = block_lines(block), defaultdict(str)
        for line, page in lines:
            by_page[page] += line
        names = (
            "".join(line for line, _ in lines[: head_lines(block)])
            if block["kind"] == "table"
            else ""
        )
        for page, text in by_page.items():
            pages[page].append(
                (f"(앞쪽에서 이어진 표)\n{names}" if names and page != lines[0][1] else "")
                + text.strip("\n")
            )
    return {page: "\n\n".join(some) for page, some in pages.items()}


def pdf_path(doc_id):
    """공고의 PDF. 떼어 둔 공고이거나 목록에 없거나 파일이 없으면 None"""
    if doc_id in blocked() or doc_id not in details():
        return None
    folder, path = (ROOT / "data").resolve(), (ROOT / "data" / details()[doc_id]["file"]).resolve()
    return path if path.is_relative_to(folder) and path.is_file() else None


def forget(state, kind, index, catalog):
    """기억한 조건 하나를 지운 상태를 돌려준다. 공고를 가리키던 조건을 지우면 그것으로 정한 공고도 놓는다. 없는 줄이면 그대로 둔다.

    앞의 물음도 비운다. 지운 값이 남아 있으면 다음 차례에 되살아난다. 되묻는 중이면 그 물음에 답해야 하므로, 지운 값이나 같은 수가 적혀 있을 때만 비운다.
    같은 수라도 `3명`과 `3차`처럼 다른 것의 수임이 뚜렷하면 남긴다."""
    state, _ = read_state(state, catalog)
    if (
        kind not in ("applicant", "search")
        or isinstance(index, bool)
        or not isinstance(index, int)
        or not 0 <= index < len(state[kind])
    ):
        return state
    gone = state[kind].pop(index)
    if kind == "search" and gone["field"] in NAMES:
        state["focus_doc_ids"], state["candidate_doc_ids"] = [], []
    state["asked_fields"] = [
        f for f in state["asked_fields"] if f != ASKED_AS.get(gone["field"])
    ]  # 지운 것은 다시 물을 수 있다

    def numbers(t):
        return {
            *((n, UNITS.get(unit)) for n, unit in re.findall(r"(\d+)\s*(\D?)", t.replace(",", ""))),
            *((str(won), None) for won, _ in amounts(t)),
        }

    text, same = (
        state["question"]["text"],
        lambda a, b: a[0] == b[0] and (None in (a[1], b[1]) or a[1] == b[1]),
    )
    if (
        not state["asking"]
        or squeeze(gone["value"]) in squeeze(text)
        or any(same(a, b) for a in numbers(gone["value"]) for b in numbers(text))
    ):
        state["question"]["text"] = ""
    return state


class Watched:
    """client.messages.create를 그대로 넘기고, 요청한 모델과 답한 모델이 다른지 적어 둔다. 2027-01-01에 API가 알림 없이 다른 모델로 답한 일이 있었다."""

    def __init__(self, client):
        self.client, self.messages, self.swapped = client, self, {}

    def create(self, **asked):
        message = self.client.messages.create(**asked)
        got = getattr(message, "model", None) or asked["model"]
        if not same_model(asked["model"], got):
            self.swapped[got] = asked["model"]
        return message


class Service:
    def __init__(self, client, catalog, searcher, as_of=None):
        self.client, self.catalog, self.searcher, self.as_of = client, catalog, searcher, as_of
        catalog.as_of = as_of or catalog.as_of
        catalog.veil(blocked())  # 표를 연 채로 건네받아도 막은 공고의 것은 들고 있지 않는다

    @classmethod
    def load(cls, env_file=None, as_of=None):
        """설정 파일의 자리를 주지 않으면 환경 변수의 키를 쓴다. 둘 다 없으면 켜지 않는다. 켜 두면 모든 물음에 잠시 뒤에 다시 물으라고만 답한다. 표준 출력은 MCP가 쓰는 길이라 여기에 글을 찍지 않게 막는다."""
        if env_file is None and not (
            os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        ):
            raise SystemExit(
                "LLM의 키가 없어 켜지 않았습니다. --env-file이나 환경 변수 NOTICE_RAG_ENV_FILE로 설정 파일의 자리를 알려 주세요."
            )
        with contextlib.redirect_stdout(sys.stderr):
            from notice_rag.answering import make_client
            from notice_rag.search import Searcher

            searcher, lock = Searcher.load(), threading.Lock()
            encode = searcher.encode

            def one_at_a_time(question):  # 모델을 읽는 동안 온 물음이 모델을 또 읽지 않게 한다
                with lock:
                    return encode(question)

            searcher.encode = one_at_a_time
            return cls(make_client(env_file), Catalog(as_of=as_of), searcher, as_of)

    def warm_up(self):
        """첫 물음이 기다리지 않게 임베딩 모델을 뒤에서 미리 읽는다."""

        def read():
            with contextlib.suppress(
                Exception
            ):  # 여기서 못 읽으면 첫 물음에서 다시 읽고, 그때 알린다
                self.searcher.encode("공공임대 공고")

        threading.Thread(target=read, daemon=True).start()

    def today(self):
        """기준일을 정해 주지 않았으면 켜 둔 채 날이 바뀌어도 오늘로 본다."""
        if self.as_of is None:
            self.catalog.as_of = date.today()
        return self.catalog.as_of.isoformat()

    def ask(self, question, state=None):
        """사용자의 말 하나와 앞의 상태 → {action, text, sources, ask, warnings, state, as_of, notice, model_note}"""
        as_of, text = self.today(), tidy_text(question, QUESTION_LIMIT)
        kept, _ = read_state(state, self.catalog)  # 답하지 못해도 기억은 지킨다
        client = Watched(self.client)  # 함께 온 물음과 섞이지 않게 물음마다 새로 만든다

        def result(action, words, new=kept, sources=(), ask=(), warnings=()):
            return {
                "action": action,
                "text": words,
                "sources": list(sources),
                "ask": list(ask),
                "warnings": list(warnings),
                "state": new,
                "as_of": as_of,
                "notice": NOTICE_LINE,
                "model_note": " ".join(
                    f"정해 둔 모델({wanted})이 아니라 {got}이(가) 답했습니다."
                    for got, wanted in client.swapped.items()
                )
                + (
                    " 답이 평소와 다를 수 있습니다." if client.swapped and action != "error" else ""
                ),
            }

        if text is None:
            return result("error", f"물음은 1자에서 {QUESTION_LIMIT:,}자까지의 글이어야 합니다.")
        try:
            reply = take_turn(
                text,
                state,
                client=client,
                catalog=self.catalog,
                searcher=self.searcher,
                hide=blocked(),
            )
        except Exception as error:
            tell(error, "답을 만들지 못함")
            return result("error", OTHER_MODEL if client.swapped else FAILED)
        words, held = (
            reply.text,
            [self.catalog.notices[d].name for d in reply.doc_ids if d in blocked()],
        )
        if held and (
            reply.action in ("answer", "not_found") or reply.action == "ask" and reply.sources
        ):  # 다른 공고와 섞어 물으면 막은 공고만 말없이 빠진다
            words += f"\n- 평가용으로 떼어 둔 공고라 내용은 확인하지 않았습니다: {', '.join(held[:5])}{f' 등 {len(held)}개' if len(held) > 5 else ''}."
        return result(
            reply.action,
            words,
            reply.state,
            [{k: s[k] for k in ("doc_id", "name", "pages")} for s in reply.sources],
            reply.ask,
            reply.warnings,
        )

    # ---- 공고 찾기

    def card(self, doc_id):
        notice = self.catalog.notices[doc_id]
        return {
            "doc_id": doc_id,
            "name": notice.name,
            "announced": notice.announced.isoformat(),
            "apply_period": list(self.catalog.period(doc_id) or []),
            "status": self.catalog.progress(doc_id),
            "url": "" if doc_id in blocked() else notice.url,
        }

    def find(self, **conditions):
        """조건에 맞는 공고 → {notices, unchecked, notes, total, unchecked_total, as_of}. LLM을 부르지 않는다.

        공고의 이름과 날짜로 먼저 고르고, 지역이나 금액처럼 집을 가리키는 조건은 임대조건 표에서 본다. 표를 볼 수 없는 공고는 맞는다고 하지 않고 unchecked에 둔다.
        """
        as_of, held, said, notes = self.today(), blocked(), {}, []
        for name, value in conditions.items():
            if value is None or value == "":
                continue
            text = tidy_text(
                f"{value}원"
                if name in ("deposit_max", "rent_max") and str(value).strip().isdecimal()
                else str(value),
                VALUE_LIMIT,
            )
            clean = (
                normalize(name, text)
                if text
                and any(c.isalnum() for c in re.sub("형|타입", "", text))
                and name in {**SEARCH, "group": 0}
                else None
            )  # 기호만 있으면 모두 맞는 것이 된다
            if clean is None:
                return {
                    "notices": [],
                    "unchecked": [],
                    "unchecked_total": 0,
                    "notes": [
                        f"`{LABELS.get(name, '모르는 조건')}`에 쓸 수 없는 값이라 찾지 않았습니다. 도구 설명에 있는 꼴로 다시 적어 주세요."
                    ],
                    "total": 0,
                    "as_of": as_of,
                }
            said[name] = clean
        search = [{"notice": 1, "field": f, "value": v} for f, v in said.items() if f != "group"]
        person = (
            [
                {
                    "whose": "본인",
                    "field": "group",
                    "value": said["group"],
                    "source_text": said["group"],
                }
            ]
            if "group" in said
            else []
        )
        choice = self.catalog.choose([(f, said[f]) for f in ABOUT_NOTICE if f in said])
        ids = [d for d in choice.doc_ids if self.catalog.notices[d].announced <= self.catalog.as_of]
        if person:
            ids, unfit = for_groups(
                self.catalog, ids, read_person("", person, self.catalog.as_of, "본인")
            )
            notes += [
                f"`{said['group']}`이(가) 신청할 수 있는 유형인지는 공고의 신청 자격을 확인해야 합니다"
            ] * unfit
        tests, listed, unchecked = filters("", search, person), [], []
        for d in live_first(self.catalog, ids):
            if (
                d in held or not self.catalog.supply[d]
            ):  # 떼어 둔 공고는 집의 조건을 맞춰 보지도 않는다. 맞는지 아닌지도 내용이다
                why = (
                    "평가용으로 떼어 둔 공고라 이름과 날짜만 보입니다"
                    if d in held
                    else "임대조건 표를 읽지 못해 집의 조건은 확인하지 못했습니다"
                )
                (unchecked if tests else listed).append(
                    {**self.card(d), "homes": None, "note": why}
                )
                continue

            def look(some):
                return supply_section(self.catalog.notices[d], self.catalog.supply[d], some).rows

            rows, others = look(tests), look([t for t in tests if t[0] != "대상"])
            kind = self.catalog.notices[d].series[1]
            meant = (
                said.get("group") in FAMILY_GROUPS
                and kind in FOR_FAMILY
                or said.get("group") in YOUTH_GROUPS
                and kind in FOR_YOUTH
            )  # `청년 매입임대`는 표에 대상이 없어도 청년의 것이다
            if meant and others and not rows:  # 표의 대상이 `일반`과 `주거약자`인 미리내집
                rows = others
            # 첨부 목록의 대상은 금액을 나누는 이름이다. 누가 신청하는지는 공고문의 표로 본다
            own = [r for r in others if not r["source_file"]] or others
            fit = [
                r
                for r in rows
                if person and any(w in r["target_group"] for w in GROUP_WORDS[said["group"]])
            ]
            planned = planned_note(rows or others)
            if planned and (rows or said.get("group") not in YOUTH_GROUPS):
                unsure = (
                    f". `{said.get('group')}`이(가) 신청할 수 있는지는 신청 자격을 확인해야 합니다"
                )
                (unchecked if tests else listed).append(
                    {
                        **self.card(d),
                        "homes": home_summary(rows or others),
                        "note": planned[0] + unsure * bool(person and not fit),
                    }
                )
            elif (
                person
                and not meant
                and others
                and not fit
                and not any(
                    w in r["target_group"]
                    for r in own
                    for words in GROUP_WORDS.values()
                    for w in words
                )
            ):
                unchecked.append(
                    {
                        **self.card(d),
                        "homes": home_summary(others),
                        "note": f"임대조건 표의 대상이 계층으로 나뉘어 있지 않습니다. `{said['group']}`이(가) 신청할 수 있는지는 신청 자격을 확인해야 합니다",
                    }
                )
            elif rows or not tests:
                listed.append({**self.card(d), "homes": home_summary(rows)})
        unchecked.sort(
            key=lambda n: n["doc_id"] in held
        )  # 떼어 둔 공고는 뒤에 둔다. 나머지의 차례는 그대로다
        if not listed:
            notes.append(
                f"조건에 맞는지 확인된 공고는 없고, 더 확인해야 하는 공고가 {len(unchecked)}개 있습니다"
                if unchecked
                else "조건에 맞는 공고가 없습니다"
            )
        return {
            "notices": listed[:MOST],
            "unchecked": unchecked[:MOST],
            "notes": choice.notes + notes,
            "total": len(listed),
            "unchecked_total": len(unchecked),
            "as_of": as_of,
        }

    # ---- 원문 보기

    def source(self, doc_id, page):
        """공고 한 쪽의 글 → {found, doc_id, name, page, pages, text, truncated, url, message}"""
        number = (
            str(doc_id).strip().zfill(2)
            if isinstance(doc_id, str)
            and len(doc_id) <= VALUE_LIMIT
            or type(doc_id) is int
            and 0 <= doc_id < 1000
            else ""
        )

        def no(message, **more):
            return {
                "found": False,
                "doc_id": number,
                "name": "",
                "page": page if isinstance(page, int) else None,
                "pages": 0,
                "text": "",
                "truncated": False,
                "url": "",
                "message": message,
                **more,
            }

        if number not in self.catalog.notices or number not in details():
            return {
                **no(
                    "그런 번호의 공고가 없습니다. ask_notice의 sources나 find_notices의 doc_id를 그대로 적어 주세요."
                ),
                "doc_id": "",
            }
        name, url = self.catalog.notices[number].name, self.catalog.notices[number].url
        if number in blocked():
            return no(HIDDEN.replace("답을 만들지", "내용을 보이지"), name=name)
        info = details()[number]
        about = {"name": name, "pages": info["pages"], "url": url}
        if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= info["pages"]:
            return no(f"이 공고는 1쪽에서 {info['pages']}쪽까지입니다.", **about)
        text = page_texts(number).get(page, "")
        if not text:
            return no(
                "이 쪽에는 읽어 둔 글이 없습니다. 표지나 목차이거나 그림일 수 있습니다. 공고문에서 확인해 주세요.",
                **about,
            )
        return {
            "found": True,
            "doc_id": number,
            "page": page,
            "text": text[:PAGE_LIMIT],
            "truncated": len(text) > PAGE_LIMIT,
            "message": "",
            **about,
        }


def home_summary(rows):
    """맞는 집의 줄 → 어디의 집이고 얼마부터 얼마인지. 기본 금액과 평균, 보증금을 바꿔 낸(전환한) 금액은 섞지 않는다."""
    if not rows:
        return None

    def names(name, most):
        return list(dict.fromkeys(r[name] for r in rows if r[name]))[:most]

    def money(some):
        return {
            k: v
            for k, v in (
                ("deposit", spread(some, "deposit_krw")),
                ("monthly_rent", spread(some, "monthly_rent_krw")),
            )
            if v
        }

    def home(r):
        return (
            r["units_group"],
            r["target_group"],
            r["area_raw"],
            r["housing_type"],
            r["unit_no"],
        )  # 소득 구간은 기본과 전환의 칸에 다르게 적힌 공고가 있어 보지 않는다

    average, turned = (
        [r for r in rows if r["rent_option"] == "평균"],
        [r for r in rows if r["rent_option"] in (UP, DOWN)],
    )
    basic = [r for r in rows if r["rent_option"] not in ("평균", UP, DOWN)]
    shown = money(basic) or {f"average_{k}": v for k, v in money(average).items()}
    only_turned = money([r for r in turned if home(r) not in set(map(home, basic))])
    if only_turned:
        shown["after_conversion"] = {
            **only_turned,
            "note": "보증금을 올리거나 내려 바꾼 금액으로만 조건에 맞는 집입니다. 바꾸기 전의 금액은 다릅니다",
        }
    return {
        "districts": names("district", 25),
        "complexes": names("complex_name", 15),
        "targets": names("target_group", 10),
        **(shown or {"money": "공고문의 표에 금액이 없습니다"}),
        "pages": sorted({int(r["page"]) for r in rows if r["page"]})[:10],
    }
