"""무엇이 빠졌는지 정하고 되묻는 말 쓰기. LLM은 조건을 뽑을 때만 쓰고, 정하는 일과 묻는 말은 코드가 한다 (D-009).

    python -m notice_rag.asking "이번 SH 청년 매입임대 2차 저도 신청할 수 있어요?" --as-of 2027-01-01 --env-file 저장소_밖의_설정_파일

묻는 때와 세는 법은 experiments/asking/rules.md에 있다. 필수 조건은 docs/kjs83036/DESIGN.md의 조건 필드를 따르고, 유형을 알면 그 유형의 공고가 따지는 것만 묻는다 (D-025).
빠진 것은 한 번에 모아 묻고 최대 2번까지만 묻는다. 그래도 모르는 것은 unknown에 남기고 경우를 나눠 답하게 한다.
"""

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from notice_rag.notices import YEARS_AGO, Catalog, at_complex, in_region, squeeze

MAX_ASKS = 2
SHOW = 5  # 한 번에 보일 공고의 수
NOTICE, COMPARE_WITH, COMPARE_ON, WHAT, REGION = (
    "공고",
    "견줄 공고",
    "견줄 항목",
    "궁금한 것",
    "지역",
)
AGE, GROUP, HOUSING, RESIDENCE, MARITAL, MARRIED_ON, CHILDREN, INCOME, SAVINGS = (
    "나이",
    "계층",
    "무주택 여부",
    "거주지",
    "혼인 여부",
    "혼인신고일",
    "자녀",
    "소득",
    "청약통장",
)
SPOUSE_INCOME, MEMBERS, EARNERS = (
    "배우자의 소득",
    "가구원 수",
    "맞벌이 여부",
)  # 부부가 함께 심사받는 유형에서 소득이 걸리는지 물었을 때만 묻는다
ASSETS = "자산"  # 신청할 수 있는지 되물을 때 소득과 함께 묻는다. 이것만으로 되묻지는 않는다 (D-036)
ASKED_AS = {
    "age": AGE,
    "group": GROUP,
    "housing": HOUSING,
    "residence": RESIDENCE,
    "marital": MARITAL,
    "married_for": MARRIED_ON,
    "children": CHILDREN,
    "child_age": CHILDREN,
    "income": INCOME,
    "assets": ASSETS,
    "savings": SAVINGS,
    "household_size": MEMBERS,
    "region": REGION,
}  # 기억하는 조건의 이름 → 물을 때의 이름
PERSONAL = (AGE, GROUP, HOUSING, RESIDENCE, MARITAL, MARRIED_ON, CHILDREN, INCOME, SAVINGS)
ONCE = (
    *PERSONAL,
    ASSETS,
    SPOUSE_INCOME,
    MEMBERS,
    EARNERS,
    REGION,
)  # 한 번만 묻는 것. 모른다거나 상관없다고 하면 상태에 담을 값이 없다
# 유형 → (신청할 수 있는지 물을 때, 순위만 물을 때). 공고에서 읽은 쪽은 rules.md의 3절에 있다. 계층에 따라 바뀌는 것은 needs_of에 있다
YOUTH = ((AGE, HOUSING, MARITAL), (INCOME,))
NEWLYWED = ((HOUSING, MARRIED_ON), (MARRIED_ON, CHILDREN))
NEEDS = {
    "청년 매입임대": YOUTH,
    "기숙사형 청년주택": YOUTH,
    "청년안심주택": ((GROUP, AGE, HOUSING), (GROUP, INCOME)),
    "행복주택": ((GROUP, AGE, HOUSING, RESIDENCE), (GROUP, RESIDENCE)),
    "신혼희망타운": ((HOUSING, MARRIED_ON, RESIDENCE), (RESIDENCE,)),
    "신혼·신생아 매입임대": NEWLYWED,
    "신혼·신생아 매입임대Ⅰ": NEWLYWED,
    "신혼·신생아 매입임대Ⅱ": NEWLYWED,
    "일반주택형 미리내집": NEWLYWED,
    "미리내집": ((RESIDENCE, HOUSING, MARRIED_ON),) * 2,
    "장기전세주택": ((RESIDENCE, HOUSING), (SAVINGS,)),
}
BASIC = ((AGE, HOUSING, RESIDENCE, GROUP),) * 2  # 유형을 모를 때의 넷
YOUTH_GROUPS, COUPLE = {"대학생", "청년", "사회초년생"}, {"신혼부부", "예비신혼부부"}
FAMILY_GROUPS = COUPLE | {"한부모가족", "신생아 가구"}
MANY_GROUPS = (
    "행복주택",
    "청년안심주택",
    "매입임대",
)  # 이 밖의 유형은 한 계층의 것이거나 계층을 나누지 않는다
FOR_YOUTH = {k for k, v in NEEDS.items() if v is YOUTH}
FOR_FAMILY = {k for k, v in NEEDS.items() if v is NEWLYWED} | {"미리내집", "신혼희망타운"}
ELIGIBILITY, MONEY_LIMIT, COMPARING, TARGET = (
    "신청 자격과 예외",
    "소득·자산 기준과 계산",
    "공고 사이의 비교",
    "유형과 대상",
)
OPEN, CLOSED = ("접수 예정", "접수 중"), "접수 끝남"
# 공고를 고르는 데 쓰는 것. 말로 적는 순서이기도 하다
PICKS = {
    "agency": "기관",
    "region": "지역",
    "complex": "단지",
    "category": "유형",
    "announced": "공고한 때",
    "round": "회차",
    "status": "접수 상태",
}
NAMED_BY = (
    "agency",
    "category",
    "announced",
    "round",
    "status",
)  # 앞에서 정해진 공고가 지금 조건과 어긋나는지 볼 때 쓰는 것
HOME_ONLY = {
    "deposit_max": "보증금",
    "rent_max": "월 임대료",
    "housing_type": "주택형과 넓이",
}  # 집을 고르는 것이라 공고를 고를 때는 보지 않는다

# 공고 이름에만 있고 조건의 필드에는 자리가 없는 말 → 질문에서 찾을 말
NAME_WORDS = {
    "전세형": "전세형",
    "공공한옥": "한옥",
    "산업단지형": "산업단지|산단",
    "기숙사": "기숙사",
    "잔여세대": "잔여",
}
LEAVE_OUT = r"(?:형|주택)?\s*(?:은|는|이|가)?\s*(?:말고|말구|아니|아닌|빼고|빼면|뺀|제외)"
INDUSTRIAL = "산업단지 근로자"  # 산업단지형 공고만 뽑는 계층
# 계층 → 임대조건 표의 대상에서 찾을 말
TARGETS = {
    "대학생": ("대학생",),
    "청년": ("청년",),
    "사회초년생": ("청년",),
    "고령자": ("고령자",),
    "주거급여수급자": ("주거급여",),
    INDUSTRIAL: ("산업단지",),
} | {g: ("신혼", "신생아", "한부모") for g in FAMILY_GROUPS}

CAN_APPLY = re.compile(
    r"(?:신청|지원|접수|청약|넣을|넣어도)\s*(?:이|은|도|할|하실)?\s*(?:수|가능|자격|되|돼|될)|자격|들어갈\s*수"
)
MAY_I = re.compile(r"되나[요여]|되는지|될까|되려나|돼요|되요|가능한(?:지|가)|가능할까")
RANK = re.compile(
    r"(?:몇|무슨|어느|어떤)\s*순위(?:\S{0,2}\s*(?:되|돼|될|해당)\S*)?|순위[가는를도]?\s*(?:어떻게|어디|뭐|무엇|몇|궁금|알)\S*(?:\s*(?:되|돼|될)\S*)?"
    r"|\d\s*순위\s*(?:인가|일까|이에|예요|(?:이|가|는|도)?\s*(?:맞|되|돼|될)|에\s*(?:해당|들))\S*"
)
COUNTED = re.compile(
    r"(?:포함|인정|간주)\s*(?:되|돼|될|하|해|받)\S*|(?<!기준에\s)(?<!기준에)들어(?:가|갈)(?!\s*수|고\s*싶)\S*|(?<![저나리희])(?:도|은|는)\s*(?:\S+\s*)?기준에\s*들어(?:가|갈)\S*|로\s*(?:보|봐|치|쳐)\S*"
)  # 누가 되는지가 아니라 누구를 세는지 묻는 말. `퇴직금도 소득 기준에 들어가요?`는 맞고 `650만원인데 소득 기준에 들어가요?`는 아니다
ENDING = r"\S*(?:\s*(?:수|가능|되|돼|될|괜찮|있|없|거|건|게|것)\S*)*"
FOR_ALL = re.compile(
    rf"만\s*(?:신청|지원|청약|접수|넣|들어가|되|돼|가능|받|뽑){ENDING}"  # `가족만 넣을 수 있는 거죠?`
    rf"|(?:하나씩|한\s*곳씩|각각|나눠서?|두\s*(?:군데|곳)(?:\s*(?:다|모두))?|동시에?|중복(?:으로)?|한\s*팀으로|공동(?:으로)?)\s*(?:신청|지원|청약|접수|넣|당첨){ENDING}"
)  # 겹쳐 신청하기
ONE_POINT = re.compile(
    r"(?<![0-9가-힣])(?:(나이|연세)|(소득|월소득|월급)|집|주택|아파트|차|자동차|재산|자산)\s*(?:(?:이)?면\s|때문에|만으로|(?:이|가)?\s*있(?:으면|어도))"
)  # `어머니 나이면`, `제 집 때문에`. 기준 하나만 물었다. `3차면`, `행복주택이면`은 아니다
MYSELF = re.compile(r"(?:저|나)(?:도|는)?|제가|내가|(?:저희|우리)(?:도|는|가)")
SUBJECT = re.compile(r".*[가-힣](?:도|은|이|가|(?<![사있없하되받가오보주쓰내])는)")
APPLY_TARGET = re.compile(r"(?:신청|입주|공급)\s*대상")
# 신청할 수 있는지를 열어 놓고 묻는 말. `공대생이니까 2순위로 넣으면 되는 거 맞죠?`나 `서명까지 받아야 하나요?`는 규칙 하나를 묻는 것이라, 나머지 조건을 몰라도 공고로 답한다 (D-034)
NEUTRAL = r"(?:나요|나여|가요|까요?|까여|어요|어여|아요|은가|는가|는지|은지|한지|을지|될지|니|냐|돼요?|되요|됨|는데요?|궁금\S*|[?？])"
OPEN_ASK = re.compile(
    rf"(?:^|[.?？!,\n]\s*|(?<![가-힣])(?:(?:저|저희|우리|나|부부)(?:도|는|가)?|내가|제가)\s*)(?:되나[요여]|될까요?|되려나|(?:돼요|되요)\s*[?？]|가능(?:한가|할까|해)요?)|(?:신청|지원|접수|청약|넣|들어가|입주)[^.?？!\n]{{0,12}}?(?:수\s*(?:는|도|가)?\s*있|가능|되|돼|될)(?!\S*(?:죠|지요|는\s|은\s|는데\s))[^.?？!\n]{{0,6}}{NEUTRAL}|(?:자격|대상)(?:이|은|도|에|요건|조건)?\s*(?:되|돼|될|있|없|맞|해당|뭐|무엇|어떻|궁금|알)(?!\S*(?:죠|지요))"
)
SELF_OK = re.compile(
    r"(?<![가-힣])(?:저|나|저희|우리|제가|내가|저희가|우리가)(?:도|는)?\s*되는\s*(?:건가|(?:거|건|것|게)\s*(?:지|죠|맞|예|인가))"
)  # `청년으로 넣으면 저 되는 거 맞죠?`는 규칙이 아니라 내가 되는지를 묻는다
STEP = re.compile(
    r"서류|대리|인터넷|방문|등기|우편|제출|접수|[해아어내]도\s"
)  # 절차 하나를 확인하는 말이면 `저 되는 거 맞죠?`도 규칙을 묻는 것이다
MY_MONEY = re.compile(
    r"(?:제|내|저희|우리)\s*(?:\S+\s*)?(?:소득|월급|연봉|벌이|수입)|제가|내가|대출"
)  # 내 소득이 걸리는지 묻는 말
HOW_MUCH = re.compile(
    r"얼마\s*(?:까지|이하|이내|미만|아래|(?:를|을)?\s*넘으면)|얼마(?:여야|이어야)|몇\s*(?:백|천)?\s*만\s*원?\s*(?:까지|이하|이내|미만)"
)  # `소득이 월 얼마까지면 돼요?`는 기준 금액을 묻는다
PASSES = re.compile(
    r"걸리|걸려|걸릴|넘[나어을는]|들어[가갈]|맞[나는아을]|되나|돼|될까|괜찮|초과|해당|가능"
)  # 기준에 드는지를 묻는 말. `3인 가구는 얼마예요?`는 아니다
BOTH_EARN = re.compile(
    r"맞벌이|외벌이|홑벌이|혼자|둘이|둘\s*다|두\s*사람|합쳐|합치|합친|합하|합해|합산|(?<!신혼)(?<!신혼\s)부부|벌어|벌고|벌이|버는|버시|일해|일하|전업|주부|직장|홀로|이혼|사별|한\s*부모"
)  # 누가 버는지를 이미 말했다
ALREADY_IN = re.compile(
    r"(?:심사|제출)\s*대상자?\s*(?:가|로|에)?\s*(?:됐|되었|선정됐|선정되었|뽑혔|들었)(?!다면|으면|더라|는지|을|다\s*치|다고\s*치)|당첨(?:자\s*(?:가|로))?\s*(?:됐|되었)(?!다면|으면|더라|는지|을|다\s*치|다고\s*치)|(?:주택|임대|미리내집|공고|모집|\d차)\s*(?:을|를|에)?\s*(?:신청|접수|청약)(?:을|를)?\s*(?:했는데|했어요|했습니다|했고|해\s*(?:놨|놓았|뒀|두었))"
)  # 이미 신청한 공고의 다음 일을 묻는다. `전세대출은 신청했어요`는 아니다. `당첨됐는지 언제 알아요?`, `당첨됐을 때`는 아직 모르는 사람의 말이다
ANOTHER_TIME = re.compile(
    r"이번|다음|새로|다시|또\s|떨어졌|떨어진|탈락|낙첨|부적격|포기|취소|못\s*[했냈넣]|안\s*[됐되돼]|작년|지난|예전|전에|친구|지인|동생|언니|오빠|누나|형이|형은|부모|엄마|아빠|남편|아내|중복|자격|(?:주택|임대|집|공고)도\s|(?:넣|신청|지원)\S{0,2}\s*수|(?:넣|신청|접수|청약|지원)\S{0,2}\s*(?:려|고\s*싶|ㄹ까|을까|할까|볼까)|(?:접수|신청|모집)\S*\s*(?:언제|며칠|시작|마감)"
)  # 지난 이야기를 하고 다른 공고를 묻는 말
# 접수가 끝난 뒤의 일과 일정 표의 이름. 언제인지 물으면 이미 신청하고 기다리는 사람일 수 있다 (D-026)
AFTER_CLOSING = (
    (re.compile(r"서류\s*(?:심사|제출)?\s*(?:대상자?)?\s*(?:발표|결과)"), "서류제출 대상자 발표"),
    (re.compile(r"발표|결과|당첨\S*는지|예비\s*(?:번호|순번)"), "당첨자 발표"),
    (re.compile(r"계약"), "계약체결"),
    (re.compile(r"서류"), "서류제출"),
)
WHEN = re.compile(r"언제|며칠|몇\s*(?:월|일|시)|날짜|일정|발표일|계약일|빠르|빨라")
GOING_TO = re.compile(
    r"(?:넣|신청|지원|접수|청약)\S{0,2}\s*(?:려|면|고\s*싶|을까|할까|볼까|예정)"
)  # 아직 신청하지 않은 사람의 말
STILL = re.compile(
    r"(?:이래도|그래도|이런데도|그런데도)\s"
)  # `수급자는 어머니예요. 이래도 1순위가 돼요?`는 방금 말한 사정 하나가 걸리는지 묻는 것이다
# `29살인데 청년 매입임대 2차 되나요?`처럼 자기 이야기를 하며 되는지 묻는 말. `동의서를 안 내도 되나요?`는 아니다
ABOUT_ME = re.compile(
    r"(?<![가-힣])(?:저|나|제가|내가|저희|우리)(?:도|는|가|한테)?(?![가-힣])|\d+\s*(?:살|세)(?![가-힣]*까지)|인데\s"
)
AM_I_OK = re.compile(
    r"(?:(?<![도면])(?<![도면]\s)|(?<=[저나희리]도\s))(?:되나[요여]|되는지|될까|되려나|돼요|되요|됨)|(?:신청|지원|접수|청약|입주|넣)\S*\s*괜찮|살\s*수\s*있(?:나|을까|어)|(?:신청|지원|접수|청약|입주)\s*(?:이|은|도)?\s*(?:되|돼|될|가능|못\s*하)|(?:신청할|지원할|접수할|청약할|입주할|넣을|들어갈)\s*수\s*있(?:는\s*(?:건|거예|거에|거야)|는지|을까|나|어)|(?:대상|탈락)인가|조건(?:이|에)?\s*(?:되|돼|맞)|가능(?:한가|할까|해)"
)
ASKS = re.compile(r"[?？]|(?:나요|까요|가요|죠|는지|은지|한지|을까|을지|알려\s*(?:줘|주))")
VAGUE = re.compile(
    r"달라|다른|차이|낫|나은|나아|나을|좋|괜찮|유리|추천"
)  # `둘 중에 어디가 나아요?`는 무엇으로 견줄지 알 수 없다
WHICH = re.compile(r"어느|어디|어떤|뭐|무엇|뭘|누가|언제|몇|얼마|더\s")
NAMES_HOMES = re.compile(r"이름|어디|위치|주소|(?:어느|어떤|무슨)\s*단지")  # 공고 안의 집을 묻는 말
FINDS_ALL = re.compile(
    r"지금\s*(?:신청|접수|넣)|공고|모집|회차|차수|몇\s*차|찾아|지금까지|(?<![가-힣])(?:다|모두|전부)(?![가-힣])"
)  # 공고를 찾거나 모두 보여 달라는 말
MOVES_TO = re.compile(
    r"\s*(?:으로|로)\s*(?:옮|이사|이주|갈아|넘어|전환|바꿔|바꾸)(?!\S*\s*(?:싶|려))[^.?!,]{0,14}[.?!]*\s*$"
)  # `미리내집으로 옮겨 주나요?`. 옮겨 가는지를 묻고 끝나야 한다. `옮기고 싶어요. 접수는 언제예요?`는 미리내집을 물은 것이다
KID_AGE = re.compile(
    r"학년|초등|중학|고등|유치원|어린이집|개월|돌|(?:살|세)(?![가-힣])|살(?:이|인|짜리|배기)|세(?:이|인)"
)  # 아이의 나이를 말했는데 뽑히지 않았을 수 있다
AS_INDUSTRIAL = re.compile(r"(?:산업단지|산단)\s*근로자\s*(?:계층|자격|유형)?\s*(?:으로|로)")
MONEY_FITS = r"[^.?!]{0,20}?(?:(?:안\s*넘|넘지\s*않)(?!는지|나|을|으면|아야)|이하(?:예|이에|이고|고|라|인데|입니다)|충족(?:해|하고|합니다|했)|확인했|문제\s*없)"  # 기준에 든다고 이미 말했다
ON_BENEFIT = re.compile(
    r"(?:(?:생계|의료|주거)\s*급여|차상위|수급자)(?![^.?!]{0,12}(?:아니|안\s*받|않|면))"
)  # 급여를 받거나 차상위계층이면 소득 대신 그것으로 가른다
EACH = re.compile(
    r"(?:공고|회차|차수|연도|해)\s*(?:별|마다)|각\s*(?:공고|회차)"
)  # 여러 공고를 한꺼번에 묻는 말
FAMILY_WORDS = {
    "부모": "어머니|어머님|엄마|아버지|아버님|아빠|부모님|부모",
    "자녀": "아들|딸|아이|애|자녀",
    "배우자": "아내|와이프|남편|배우자",
    "기타": "할머니|할아버지|동생|언니|오빠|누나|형",
}
NAMES = r"(?:(?:이번|올해|작년|여기|거기|\d+(?:차|년|순위)|SH|LH|[가-힣A-Z·ⅠⅡ0-9]*(?:주택|임대|타운|미리내집|장기전세|반기)[ⅠⅡ0-9]*)(?:에|에도|로|으로|을|를)?\s+){0,6}"
APPLIES = (
    rf"\s*(?:님)?\s*(?:(?:가|이|께서|도)\s*{NAMES}(?:신청|넣|지원|접수)|(?:이름|명의)\s*(?:으로|로)\s*(?:신청|넣|지원|접수))"
    r"(?!\s*(?:했|한\s|하셨|었|은\s|하라|하래|으라|으래|(?:해|어)\s*보(?:라|래)|해\s*주|하는\s*게\s*아니|중))"
)  # 이미 한 것, 시킨 것, 도와주는 것은 아니다
FOR_ELDERS = re.compile(
    r"(?:(?:신청|접수|청약|지원)\s*해|넣어)\s*드(?:[리릴려]|린다)"
)  # `드렸는데`, `드린 적이 있는데`는 이미 한 것이다
DONE_FOR = re.compile(
    r"(?:작년|지난해|지난\s*번|저번)[^.?!\n]*?드(?:리고(?!\s*(?:싶|있|자))|려서)"
)  # `작년에 어머니 신청해 드리고 이번에는 제가`도 이미 한 것이다
CALLED = {"부모": "부모님", "자녀": "자녀분", "배우자": "배우자분", "기타": "신청하시는 분"}
EXAMPLE = "예: SH 행복주택 3차 신청 기간이 언제예요?"


@dataclass
class Person:
    """신청하는 사람이 말한 것. 다른 가족의 조건은 섞지 않는다."""

    who: str
    said: set  # PERSONAL 가운데 말한 것. 무주택 여부는 유형마다 보는 사람이 달라 따로 둔다
    groups: set
    married: bool
    own_home: set  # 본인의 집. {"무주택"}, {"유주택"}
    household_home: set  # 본인과 배우자, 가구의 집
    money: bool  # 소득, 자산, 자동차 가운데 하나라도 누구의 것이든 말했는지
    single: bool = False  # 미혼이라고 말했는지
    long_married: bool = False  # 혼인 7년이 넘었는지. 넘으면 신혼부부가 아니라 아이로 가른다
    partner_open: bool = (
        False  # 배우자의 소득을 아직 말하지 않았는지. 부부를 합친 소득을 말했으면 아니다
    )
    assets: bool = False  # 자산이나 자동차를 말했는지
    told: frozenset = (
        frozenset()
    )  # 소득을 물을 때 다시 묻지 않을 것. 부모님의 소득, 세대주 여부, 가구원 수
    household_income: bool = False  # 가구를 합친 소득을 금액으로 말했는지
    kids_undated: bool = False  # 자녀가 있다고만 하고 언제 태어났는지는 말하지 않았는지

    def home(self, kind):
        """→ (집이 있는지 말했는지, 말한 것만으로 집이 있어 안 되는지)"""
        if own_home_only(kind, self.groups):
            return bool(self.own_home) or "무주택" in self.household_home, "유주택" in self.own_home
        unsure = (
            kind in (None, "행복주택", "청년안심주택") and not self.groups
        )  # 어느 계층인지에 따라 가족의 집을 보기도 한다
        return bool(self.household_home), "유주택" in (
            self.own_home if unsure else self.household_home
        )


@dataclass
class Decision:
    action: str  # ask(되묻기), answer(답하기), no_notice(맞는 공고가 없음), chat(물음이 아님)
    doc_ids: dict  # {몇 번째 공고: [공고 번호]}. 되묻는 중이면 후보다
    ask: list = field(default_factory=list)  # 이번에 물은 항목
    unknown: list = field(default_factory=list)  # 물어도 모르는 것. 경우를 나눠 답한다
    notes: list = field(default_factory=list)  # 무엇으로 보았는지. 답에 함께 적는다
    text: str = ""  # 사용자에게 보일 말. 답할 때는 비어 있다
    asked_fields: list = field(default_factory=list)  # 앞에서 물은 것까지
    ask_count: int = 0  # 이 물음에서 되물은 횟수. 답하면 0으로 돌아간다
    focus: list = field(default_factory=list)  # 정해진 공고. 고르는 중이면 비어 있다
    shown: list = field(default_factory=list)  # 고르라고 보인 공고. 보인 차례대로다
    intent: str = ""  # 정해진 공고 안의 집을 찾는 말은 notice_content로 바뀐다
    who: str = "본인"  # 신청하는 사람


# ---- 신청하는 사람


def years_old(value, as_of):
    """`74세`, `1952년생` → 만 나이. 태어난 해만 알면 생일이 지나지 않은 것으로 센다. 읽을 수 없으면 None"""
    m = re.fullmatch(r"(\d+)(세|년생)", value)
    return (
        None
        if not m
        else int(m[1])
        if m[2] == "세"
        else as_of.year - int(m[1]) - ((as_of.month, as_of.day) != (12, 31))
    )


def years_married(value, as_of):
    """`9년`, `2020-02`, `2020-02-03` → 혼인한 지 몇 해가 찼는지. 읽을 수 없으면 0"""
    if m := re.fullmatch(r"(\d+)년", value):
        return int(m[1])
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?.*", value)
    return (
        0
        if not m
        else as_of.year
        - int(m[1])
        - ((as_of.month, as_of.day) < (int(m[2] or 12), int(m[3] or 31)))
    )


def who_applies(question, applicant, as_of):
    """누가 신청하는지. `어머니가 신청하실`처럼 적은 말, 계층을 말한 사람, 나이를 말한 부모나 다 큰 자녀의 순서로 본다."""
    near = r"(?<![가-힣A-Za-z0-9])(?:(?:우리|저희|제|내)\s*)?"  # `29형도`의 `형`은 가족이 아니다
    for whose, words in FAMILY_WORDS.items():
        if re.search(rf"{near}(?:{words}){APPLIES}", question):
            return whose
    if (
        FOR_ELDERS.search(DONE_FOR.sub("", question))
        and len(
            elders := [
                w for w in ("부모", "기타") if re.search(rf"{near}(?:{FAMILY_WORDS[w]})", question)
            ]
        )
        == 1
    ):
        return elders[0]  # `어머니 … 신청해 드리려고요`
    grouped = [r["whose"] for r in applicant if r["field"] == "group"]
    if grouped and not {"본인", "가구", "배우자"} & set(grouped):
        return grouped[0]  # `대학생인 우리 애가`
    aged = {
        r["whose"]
        for r in applicant
        if r["field"] == "age" and (years_old(r["value"], as_of) or 0) >= 19
    }
    if (
        not any(r["whose"] in ("본인", "가구") for r in applicant)
        and len(aged) == 1
        and aged <= {"부모", "자녀"}
    ):
        return aged.pop()  # `어머니가 74세인데 넣을 수 있어요?`
    return "본인"


def read_person(question, applicant, as_of, who=None):
    """understand()의 applicant → Person. who를 주면 신청하는 사람을 질문에서 다시 찾지 않는다."""
    who = who or who_applies(question, applicant, as_of)
    couple = {"본인", "배우자", "가구"} if who in ("본인", "배우자") else {who}
    mine = {who, "가구"} if who in ("본인", "배우자") else {who}

    def value(name, owners):
        return [r["value"] for r in applicant if r["field"] == name and r["whose"] in owners]

    groups, marital = set(value("group", mine)), set(value("marital", couple))
    promised = "예비부부" in marital or "예비신혼부부" in groups
    spouse = who == "배우자" or who == "본인" and any(r["whose"] == "배우자" for r in applicant)
    married = not promised and (
        bool(value("married_for", couple))
        or "기혼" in marital
        or "신혼부부" in groups
        or spouse
        and "이혼·사별" not in marital
    )
    if married or promised:
        groups.add("신혼부부" if married else "예비신혼부부")
    rank = RANK.search(question)
    ages = [a for a in (years_old(v, as_of) for v in value("age", mine)) if a is not None]
    if any(a >= 65 for a in ages):
        groups.add("고령자")
    known = {
        AGE: ages,
        GROUP: groups,
        RESIDENCE: value("residence", mine),
        MARITAL: marital or married or promised,
        MARRIED_ON: value("married_for", couple)
        or promised
        or "이혼·사별" in marital
        or groups & {"한부모가족", "신생아 가구"},
        MEMBERS: value("household_size", couple)
        or value("children", couple | {"자녀"})
        or value("child_age", couple | {"자녀"}),
        CHILDREN: value("children", couple | {"자녀"})
        or value("child_age", couple | {"자녀"})
        or "신생아 가구" in groups,
        INCOME: [v for v in value("income", couple) if v != "있음"]
        or value("rank", mine)
        and not (rank and rank[0][0].isdigit())
        or "주거급여수급자" in groups,
        SAVINGS: [
            v for v in value("savings", couple) if v != "있음"
        ],  # 있다는 말만으로는 순위를 가르는 횟수를 모른다. 소득도 얼마인지를 모른다
    }
    return Person(
        who,
        {name for name, found in known.items() if found},
        groups,
        married,
        set(value("housing", {who})),
        set(value("housing", couple)),
        any(
            r["field"] in ("income", "assets", "car")
            and (r["field"], r["value"]) != ("income", "있음")
            for r in applicant
        ),
        "미혼" in marital,
        any(years_married(v, as_of) > 7 for v in value("married_for", couple)),
        not any(
            r["field"] == "income"
            and (r["whose"] in ("배우자", "가구") or r["value"].endswith("%"))
            for r in applicant
        ),
        any(r["field"] in ("assets", "car") for r in applicant),
        told=frozenset(
            name
            for name, found in (
                ("부모님의 소득", who == "본인" and value("income", {"부모"})),
                ("세대주 여부", value("head", mine)),
                ("가구원 수", known[MEMBERS]),
                ("혼자 사는 것", "1명" in value("household_size", mine)),
            )
            if found
        ),
        household_income=any(
            r["field"] == "income" and r["whose"] == "가구" and r["value"].endswith("원")
            for r in applicant
        )
        and not any(r["field"] == "income" and r["whose"] == "배우자" for r in applicant),
        kids_undated=any(v not in ("0명", "임신 중") for v in value("children", couple | {"자녀"}))
        and not value("child_age", couple | {"자녀"}),
    )


def own_home_only(kind, groups):
    """본인의 집만 보는지. 청년 유형과, 행복주택·청년안심주택의 대학생과 청년이 그렇다 (rules.md의 `검토를 받고 고친 것`)."""
    return (
        kind in FOR_YOUTH
        or kind in (None, "행복주택", "청년안심주택")
        and bool(groups & YOUTH_GROUPS)
        and not groups & FAMILY_GROUPS
    )


def needs_of(kind, person):
    """유형과 계층 → (신청할 수 있는지 물을 때, 순위만 물을 때) 필요한 것. 유형을 모르면(None) 4.3절의 넷에서 시작한다."""
    apply, rank = map(list, NEEDS.get(kind, BASIC))
    groups = person.groups
    if kind == "청년안심주택":  # 어느 계층이든 19~39세여야 한다
        if groups & FAMILY_GROUPS:
            return apply + [MARRIED_ON], [MARRIED_ON, CHILDREN]
        return apply + [MARITAL] * bool(
            groups & YOUTH_GROUPS or not groups
        ), rank  # 결혼했는지로 청년과 신혼부부가 갈린다
    if kind in (None, "행복주택"):
        ageless = {"대학생", "한부모가족", "신생아 가구"} | ({"사회초년생"} if kind else set())
        if groups & COUPLE and groups <= COUPLE | YOUTH_GROUPS:
            apply[apply.index(AGE)] = MARRIED_ON  # 신혼부부는 나이가 아니라 혼인 기간으로 가른다
        elif groups & ageless:
            apply.remove(AGE)
        if kind and groups & YOUTH_GROUPS and not groups & FAMILY_GROUPS:
            apply.append(MARITAL)
    if kind in FOR_YOUTH and "대학생" in groups:
        apply.remove(AGE)
    if (
        "한부모가족" in groups
        and not groups & YOUTH_GROUPS
        and kind not in FOR_YOUTH | {"미리내집", "장기전세주택"}
    ):
        apply.append(CHILDREN)  # 6세 이하 자녀가 있어야 한다(15번, 01번 36쪽, 27번 3쪽, 17번 1쪽)
    if NEEDS.get(kind) is NEWLYWED and person.long_married:
        apply.append(CHILDREN)  # 신혼부부는 아니지만 갓 난 아이가 있으면 신생아 가구로 넣을 수 있다
    return apply, rank


def about_me(text):
    """마지막 임자말이 묻는 사람인지. `저도 청년으로`는 그렇고 `저는 어머니랑 사는데 어머니도`는 아니다."""
    for word in reversed(text.split()):
        if MYSELF.fullmatch(word):
            return True
        if SUBJECT.fullmatch(word) and word not in ("같이", "많이"):
            return False
    return False


def only_counts(question):
    """`태아도 세대구성원에 포함되나요?`, `가족만 넣을 수 있는 거죠?`, `둘 다 넣어도 되나요?`처럼 누가 물어도 답이 같은 물음인지"""
    counted = COUNTED.search(question)
    if counted and about_me(question[: counted.start()]):
        counted = None  # `저도 청년으로 인정되나요?`는 자기 이야기다
    rest = FOR_ALL.sub("", COUNTED.sub("", question) if counted else question)
    return bool(counted or FOR_ALL.search(question)) and not (
        CAN_APPLY.search(rest) or MAY_I.search(rest) or APPLY_TARGET.search(question)
    )


def one_rule(question):
    """신청할 수 있는지를 열어 놓고 묻지 않고 규칙 하나를 묻는 말인지. 물음이 없이 조건만 말한 것은 아니다"""
    sure = re.search(r"죠|지요", question)  # `넣을 수 있는 거죠?`는 아는 규칙이 맞는지 묻는 것이다
    opened = (
        OPEN_ASK.search(question)
        or SELF_OK.search(question)
        and not STEP.search(question)
        or ABOUT_ME.search(question)
        and AM_I_OK.search(question)
        and not sure
    )
    return bool(ASKS.search(question)) and not (
        opened and not STILL.search(question) or RANK.search(question)
    )


def missing_of_money(question, person, kinds):
    """소득이나 자산이 기준에 걸리는지 물었고 하나는 말했을 때, 부부가 함께 심사받는 유형에서 결론을 바꾸는데 말하지 않은 것"""
    if (
        not kinds
        or not all(k in FOR_FAMILY for k in kinds)
        or person.who not in ("본인", "배우자")
        or person.single
    ):
        return []
    if person.assets:  # 총자산의 한도는 아이가 언제 태어났는지로 오른다
        return [CHILDREN] * person.kids_undated
    if INCOME not in person.said:
        return []
    alone = "한부모가족" in person.groups
    if (
        person.household_income
        and not alone
        and PASSES.search(question)
        and not BOTH_EARN.search(question)
    ):  # `우리 집 소득`만으로는 견줄 줄을 고를 수 없다. 가구원 수와 맞벌이인지로 금액이 갈린다
        return [MEMBERS] * (MEMBERS not in person.said) + [EARNERS]
    return [SPOUSE_INCOME] * (person.partner_open and not alone) + [MEMBERS] * (
        MEMBERS not in person.said and person.partner_open
    )


def missing_of_person(question, asked, person, kinds):
    """신청할 수 있는지, 몇 순위인지 물었을 때 그것을 가르는데 말하지 않은 것. kinds는 물은 공고마다의 유형이다."""
    if (
        any(map(only_counts, question.split("\n")))
        or one_rule(question)
        and not (asked and not asked & {ELIGIBILITY, TARGET})
    ):
        return []
    if (one := ONE_POINT.search(question)) and not RANK.search(
        question
    ):  # 나머지는 묻지 않는다. 물은 그것을 모르면 그것만 묻는다
        return [
            name
            for name, word in ((AGE, one[1]), (INCOME, one[2]))
            if word and name not in person.said
        ]
    if (
        asked and not asked & {ELIGIBILITY, TARGET} and not CAN_APPLY.search(question)
    ):  # 소득이나 자산의 기준만 물었다. 하나라도 말했으면 나머지는 경우를 나눈다
        return (
            []
            if MONEY_LIMIT not in asked
            else missing_of_money(question, person, kinds)
            if person.money
            else [INCOME]
            * (
                INCOME not in person.said
                and not (HOW_MUCH.search(question) and not MY_MONEY.search(question))
            )
        )
    rank, rest = RANK.search(question), RANK.sub("", question)
    found, whole = [], False  # whole은 순위만이 아니라 신청할 수 있는지를 물었는지
    for kind in kinds:
        said_home, owns_home = person.home(kind)
        if owns_home or person.married and kind in FOR_YOUTH:
            continue  # 말한 것만으로 신청할 수 없다
        apply, by_rank = needs_of(kind, person)
        can = not rank or bool(CAN_APPLY.search(rest) or MAY_I.search(rest))
        undated = (
            person.kids_undated and "한부모가족" in person.groups and not KID_AGE.search(question)
        )  # 아이가 있다는 말만으로는 6세 이하인지 모른다
        lacks = [
            n
            for n in (apply if can else []) + (by_rank if rank else [])
            if not (
                said_home if n == HOUSING else n in person.said and not (n == CHILDREN and undated)
            )
        ]
        found, whole = found + lacks, whole or can and bool(lacks)
    if (
        whole and "주거급여수급자" not in person.groups and not ON_BENEFIT.search(question)
    ):  # 어차피 되물을 때 결론에 드는 소득과 자산도 한 번에 묻는다. 이것만 빠졌으면 묻지 않고 경우를 나눈다 (D-036)
        found += [INCOME] * (
            INCOME not in person.said and not re.search("소득" + MONEY_FITS, question)
        ) + [ASSETS] * (not person.assets and not re.search("자산" + MONEY_FITS, question))
    return list(dict.fromkeys(found))


# ---- 공고


def published(catalog, ids):
    """기준일까지 나온 공고. 모두 뒤에 나온 것이면 그대로 둔다."""
    return [d for d in ids if catalog.notices[d].announced <= catalog.as_of] or ids


def not_found(catalog, ids, rows):
    """말한 단지와 지역 가운데 이 공고들에서 찾지 못한 것. 이것으로는 좁히지 못했으므로 맞는 것처럼 말하면 안 된다."""
    here = {"complex": catalog.has_complex, "region": catalog.has_region}
    return [
        r
        for r in rows
        if r["field"] in here and not any(here[r["field"]](d, r["value"]) for d in ids)
    ]


def by_name(catalog, ids, question):
    """`전세형`, `공공한옥`처럼 공고 이름에만 있는 말로 좁힌다."""
    for word, spoken_as in NAME_WORDS.items():
        some = [d for d in ids if word in squeeze(catalog.notices[d].title)]
        if some and re.search(
            rf"(?:{spoken_as}){LEAVE_OUT}", question
        ):  # `한옥 말고`는 그 공고를 빼 달라는 말이다
            ids = [d for d in ids if d not in some] or ids
        elif some and re.search(spoken_as, question):
            ids = some
    return ids


def settle(catalog, ids, rows, question):
    """공고 하나를 가리키는 말 → (정한 공고, 접수가 끝나 뺀 공고, 고르지 못했는지)"""
    if len(ids) < 2:
        return ids, [], False
    notices = [catalog.notices[d] for d in ids]
    if len({n.series[1] for n in notices}) == 1 and (
        any(r["field"] == "round" and r["value"] == "이전" for r in rows) or EACH.search(question)
    ):
        return ids, [], False  # 여러 공고를 한꺼번에 묻는다 (D-022)
    found_complex = any(r["field"] == "complex" for r in rows) and not any(
        r["field"] == "complex" for r in not_found(catalog, ids, rows)
    )
    repeated = len({n.series for n in notices}) == 1 and (
        found_complex or all(n.round for n in notices)
    )
    live = [d for d in ids if catalog.progress(d) in OPEN]
    if repeated and any(d not in live and waited_for(catalog, d, question) for d in ids):
        return ids, [], True  # 결과를 기다리는 사람의 공고는 늘 접수가 끝난 공고다
    if (
        repeated
        and len(live) == 1
        and all(catalog.progress(d) == CLOSED for d in ids if d not in live)
    ):
        return live, [d for d in ids if d not in live], False
    return ids, [], True


def waited_for(catalog, doc_id, question):
    """접수가 끝난 이 공고의 발표나 계약이 언제인지를 물은 것일 수 있는지. 그 날이 지났거나 이제 신청하려는 사람이면 아니다"""
    event = next((event for said, event in AFTER_CLOSING if said.search(question)), None)
    return (
        bool(event and WHEN.search(question))
        and not GOING_TO.search(question)
        and catalog.still_ahead(doc_id, event)
    )


def looks_inside(catalog, ids, rows, question):
    """계층을 묻게 될 말이 `청년안심주택에서 중랑구에 나온 단지 이름이 뭐예요?`처럼 회차만 바꿔 되풀이한 공고 안의 집을 묻는 것인지. 공고를 찾아 달라는 말은 아니다.

    갈리는 것은 회차뿐이라 계층을 물어도 좁혀지지 않는다. 한 공고를 가리키는 말로 보고 회차를 정한다."""
    notices = [catalog.notices[d] for d in ids]
    return (
        {"region"} <= {r["field"] for r in rows}
        and any(r["field"] == "category" and r["value"] in MANY_GROUPS for r in rows)
        and len({n.series for n in notices}) == 1
        and all(n.round for n in notices)
        and NAMES_HOMES.search(question)
        and not FINDS_ALL.search(question)
        and not not_found(catalog, ids, rows)
    )


def only_mentioned(question, rows, settled):
    """정해진 공고를 물으면서 다른 유형을 이름만 부른 것인지. `매입임대Ⅱ에 살다가 미리내집으로 옮겨 주나요?`의 미리내집이 그렇다. 옮겨 간다는 말이 바로 이어질 때만 본다"""
    if {r["field"] for r in rows} != {"category"} or not rows[0].get("source_text"):
        return False
    name = rows[0]["source_text"]
    here, ends = (
        question.find(name),
        [
            question.find(r["source_text"]) + len(r["source_text"])
            for r in settled
            if r.get("source_text") and r["source_text"] in question
        ],
    )
    return bool(ends) and max(ends) < here and bool(MOVES_TO.match(question[here + len(name) :]))


def kind_of(catalog, ids, rows):
    """물은 공고의 유형. 후보가 여러 유형이면 질문이 말한 유형을, 그것도 없으면 None"""
    kinds = {catalog.notices[d].series[1] for d in ids}
    if len({NEEDS.get(k, BASIC) for k in kinds}) == 1:
        return next((k for k in sorted(kinds) if k in NEEDS), None)
    return next(
        (r["value"] for r in rows if r["field"] == "category" and r["value"] in NEEDS), None
    )


def for_groups(catalog, ids, person):
    """찾은 공고에서 말한 계층이 신청할 수 없는 유형을 뺀다 → (남은 공고, 모두 빠져 그대로 두었는지)"""
    groups, out = person.groups, set()
    if groups and groups <= YOUTH_GROUPS | {"고령자"}:
        out |= FOR_FAMILY
    if person.married or groups and groups <= FAMILY_GROUPS | {"고령자"}:
        out |= FOR_YOUTH
    out |= (
        {"청년안심주택"}
        if groups == {"고령자"}
        else {"미리내집"}
        if groups == {"한부모가족"}
        else set()
    )
    left = [d for d in ids if catalog.notices[d].series[1] not in out]
    return left or ids, bool(ids) and not left


def other_targets(catalog, ids, rows, groups):
    """말한 단지가 임대조건 표에서 다른 계층만 뽑으면 그 계층들. 표에 읽을 수 없는 대상이 하나라도 있으면 빈 목록"""
    names = [r["value"] for r in rows if r["field"] == "complex"]
    whole = not names and groups == {
        INDUSTRIAL
    }  # 산업단지 근로자는 단지가 아니라 공고마다 뽑거나 뽑지 않는다
    homes = list(
        dict.fromkeys(
            h.get("target_group", "")
            for d in ids
            for h in catalog.supply[d]
            if whole or any(at_complex(h, n) for n in names)
        )
    )
    known = {word for words in TARGETS.values() for word in words}
    if not groups or groups - set(TARGETS) or not all(any(w in h for w in known) for h in homes):
        return []
    return [] if any(w in h for g in groups for w in TARGETS[g] for h in homes) else homes


def other_gender(catalog, ids, rows, gender):
    """말한 단지나 지역의 집이 모두 다른 성별의 것이면 그 성별. 성별을 적지 않은 집이 하나라도 있으면 빈 글. 표는 `여성전용`이나 `32W(여)`처럼 적는다"""
    names, regions = ([r["value"] for r in rows if r["field"] == f] for f in ("complex", "region"))
    homes = [
        h
        for d in ids
        for h in catalog.supply[d]
        if (not names or any(at_complex(h, n) for n in names))
        and (not regions or any(in_region(h, r) for r in regions))
    ]
    marks = {
        "".join(
            sex
            for sex in "남여"
            if re.search(
                rf"{sex}[성자]|\({sex}\)",
                f"{h.get('target_group', '')} {h.get('housing_type', '')}",
            )
        )
        for h in homes
    }
    other = {"남": "여", "여": "남"}.get(gender)
    return f"{other}성" if other and (names or regions) and marks == {other} else ""


# ---- 정하기


def decide(question, conditions, catalog, asked_fields=(), ask_count=0, who=None, focus=()):
    """understand()의 결과 → Decision. 나머지는 이어지는 대화에서 memory.py가 앞의 상태(4.4절)에서 꺼내 준다.

    focus는 앞에서 정해진 공고다. 말한 조건과 어긋나면 쓰지 않는다. who는 신청하는 사람이다.
    """
    intent, search, asked = conditions["intent"], conditions["search"], set(conditions["asked"])
    before = (
        [f for f in asked_fields if isinstance(f, str)]
        if isinstance(asked_fields, (list, tuple))
        else []
    )
    ask_count = ask_count if isinstance(ask_count, int) and ask_count > 0 else 0
    if intent == "unclear" and not search and not conditions["applicant"]:
        return Decision(
            "chat",
            {},
            text=f"네, 궁금한 공고가 생기면 언제든 물어보세요. {EXAMPLE}",
            asked_fields=before,
            intent=intent,
            who=who or "본인",
        )

    chosen, person = (
        catalog.choose_all(search),
        read_person(question, conditions["applicant"], catalog.as_of, who),
    )
    rows = {n: [r for r in search if r["notice"] == n] for n in chosen}
    if intent == "unclear" and search and ASKS.search(question):
        intent = "notice_content"  # 공고를 대고 무엇이든 물었으면 공고에서 찾아 답한다
    found, dropped, unsure, unfit, named = {}, [], [], False, False
    for n, choice in chosen.items():
        ids = published(catalog, choice.doc_ids)
        named_as = (
            catalog.choose(
                [
                    (r["field"], r["value"])
                    for r in rows[n]
                    if r["field"] in NAMED_BY or len(chosen) > 1 and r["field"] == "complex"
                ]
            ).doc_ids
            if focus
            else []
        )
        held = [
            d for d in focus if d in named_as
        ]  # 지역이나 단지가 그 공고에 없어도 다른 공고로 옮겨 가지 않는다. 없다고 답할 일이다. 견줄 때는 공고마다 따로 맞춘다
        if held and (intent != "find_notices" or len(held) == 1):
            intent = "notice_content" if intent == "find_notices" else intent
            found[n], named = held, True
            continue
        if (
            len(chosen) == 1
            and intent != "compare_notices"
            and len(some := by_name(catalog, ids, question)) < len(ids)
        ):
            ids, named = some, len(some) == 1
        if (
            intent in ("notice_content", "eligibility")
            and len(ids) > 1
            and ALREADY_IN.search(question)
            and not ANOTHER_TIME.search(question)
        ):
            ids = [
                d for d in ids if catalog.progress(d) != "접수 예정"
            ] or ids  # 접수를 시작하지 않은 공고에는 이미 신청했을 수 없다
        if (
            intent == "find_notices"
            and len(chosen) == 1
            and not person.groups
            and looks_inside(catalog, ids, rows[n], question)
        ):
            intent = "notice_content"
        if (
            intent == "find_notices"
            and len(chosen) == 1
            and any(
                r["field"] == "complex"
                or r["field"] == "round"
                and r["value"] not in ("이전", "최근")
                for r in rows[n]
            )
            and len(settle(catalog, ids, rows[n], question)[0]) == 1
        ):
            intent = "notice_content"  # `안심주택 26년 3차에서 마포구 집은?`은 정해진 공고 안에서 집을 찾는 것이다
        if intent == "find_notices":
            found[n], unfit = for_groups(catalog, ids, person)
        elif (
            intent == "compare_notices"
            and len(chosen) == 1
            and not any(r["field"] == "round" for r in rows[n])
        ):
            found[n] = ids  # `SH 행복주택 중에 어느 회차가 싸요?`는 끝난 회차도 견준다
        else:
            found[n], out, open_ = settle(catalog, ids, rows[n], question)
            dropped += out
            if open_ or not (choice.narrowed or named):
                unsure.append(n)
    settled_rows = [r for n in found if n not in unsure and len(found[n]) == 1 for r in rows[n]]
    aside = [
        n
        for n in unsure
        if intent == "notice_content"
        and COMPARING not in asked
        and only_mentioned(question, rows[n], settled_rows)
    ]
    unsure, found = (
        [n for n in unsure if n not in aside],
        {n: ids for n, ids in found.items() if n not in aside},
    )  # 이름만 부른 유형의 회차는 묻지 않는다
    ids = list(dict.fromkeys(d for n in found for d in found[n]))
    narrowed = named or any(c.narrowed for c in chosen.values())
    lost = {n: not_found(catalog, found[n], rows[n]) if found[n] else [] for n in found}
    empty = [
        n
        for n in found
        if not found[n]
        or intent == "find_notices"
        and lost[n]
        and lost[n] == [r for r in rows[n] if r["field"] in ("region", "complex")]
    ]
    if intent != "unclear" and (
        not ids or empty and (intent != "notice_content" and intent != "eligibility")
    ):
        others = [d for n in found if n not in empty for d in found[n]] if empty else []
        text = none_text(catalog, rows, empty or list(found), found, person) + (
            f"\n함께 말씀하신 공고는 찾았습니다: {some_of(catalog, others, SHOW)}."
            if others
            else ""
        )
        return Decision(
            "no_notice", found, text=text, asked_fields=before, intent=intent, who=person.who
        )

    targets = (
        set()
        if INDUSTRIAL in person.groups and not AS_INDUSTRIAL.search(question)
        else person.groups
    )  # 산업단지 근로자여도 청년이나 신혼부부로 넣을 수 있다. 그 계층으로 넣겠다고 했을 때만 본다
    closed_to = {
        n: homes
        for n in found
        if intent == "eligibility"
        and n not in unsure
        and (homes := other_targets(catalog, found[n], rows[n], targets))
    }
    gender = next(
        (
            r["value"]
            for r in conditions["applicant"]
            if r["whose"] == person.who and r["field"] == "gender"
        ),
        None,
    )
    other_only = {
        n: sex
        for n in found
        if intent == "eligibility"
        and n not in unsure
        and (sex := other_gender(catalog, found[n], rows[n], gender))
    }
    kinds = [
        kind_of(catalog, found[n], rows[n])
        for n in found
        if found[n] and n not in closed_to and n not in other_only
    ]  # 다른 계층이나 성별만 뽑는 집은 더 물어도 답이 같다
    if intent == "unclear":
        missing = [WHAT]
    elif intent == "find_notices":
        category = next((r["value"] for r in search if r["field"] == "category"), None)
        missing = [GROUP] * (
            not person.groups and (category is None or category in MANY_GROUPS)
        ) + [REGION] * (not {r["field"] for r in search} & {"region", "complex"})
    elif intent == "compare_notices":
        missing = [COMPARE_WITH] * (len(found) == 1 and len(ids) == 1 or not narrowed) + [
            COMPARE_ON
        ] * (
            not asked - {COMPARING} and (bool(VAGUE.search(question)) or not WHICH.search(question))
        )
    else:
        missing = [NOTICE] * bool(unsure) + (
            missing_of_person(question, asked, person, kinds) if intent == "eligibility" else []
        )

    settled = (
        narrowed and (not unsure or intent == "compare_notices") and intent != "find_notices"
    )  # 견줄 때는 둘로 읽히면 모두 견준다 (D-022)
    notes = basis(catalog, ids, dropped, intent) if settled and ids else []
    notes += [
        f"`{rows[n][0]['value']}`{josa(rows[n][0]['value'], '은', '는')} 어느 공고인지 정해지지 않아 찾지 않고, 기준으로 삼은 공고에 적힌 것만 봅니다"
        for n in aside
    ]
    notes += [
        note
        for n in found
        if (settled or n not in unsure) and found[n]
        for note in place_notes(lost[n])
    ]
    if intent not in ("find_notices", "compare_notices", "unclear"):
        notes += [none_text(catalog, rows, [n], found, person) for n in empty]

        def which(n, word):
            return (
                ", ".join(r["value"] for r in rows[n] if r["field"] in ("complex", "region"))
                if len(found) > 1
                else word
            )  # 두 곳을 물었으면 어느 쪽의 이야기인지 적는다

        notes += [
            f"말씀하신 {(at := which(n, '단지'))}{josa(at, '은', '는')} 임대조건 표에서 {', '.join(homes)}만 뽑습니다"
            if any(r["field"] == "complex" for r in rows[n])
            else f"이 공고는 임대조건 표에서 {', '.join(homes)}만 뽑고 {INDUSTRIAL}는 없습니다"
            for n, homes in closed_to.items()
        ]
        notes += [
            f"말씀하신 {which(n, '곳')}의 집은 주택 목록에 모두 {sex}용으로 적혀 있습니다"
            for n, sex in other_only.items()
        ]
    if intent == "find_notices" and narrowed:
        notes.append(
            f"지금까지 말씀하신 것에 맞는 공고는 {len(ids)}개입니다"
            if missing
            else f"맞는 공고 {len(ids)}개: {some_of(catalog, live_first(catalog, ids), SHOW)}"
        )
        notes += [
            "말씀하신 계층이 신청할 수 있는 유형인지는 공고의 신청 자격을 확인해야 합니다"
        ] * unfit
        notes += [] if missing else unchecked(catalog, search)
    ids = live_first(catalog, ids) if intent == "find_notices" else ids  # 보인 차례와 같게 남긴다
    again = [
        m for m in missing if m not in ONCE or m not in before
    ]  # 사람의 조건과 지역은 한 번만 묻는다
    if intent == "find_notices" and not narrowed and not (again and ask_count < MAX_ASKS):
        live = [
            d for d in ids if catalog.progress(d) != CLOSED
        ]  # 지역도 유형도 정하지 않았다. 지금 넣을 수 있는 것부터 보인다
        ids = live or ids
        notes.append(
            f"지역과 유형을 정하지 않아 접수가 끝나지 않은 공고부터 보입니다. {len(ids)}개: {some_of(catalog, ids, SHOW)}"
            if live
            else "접수가 끝나지 않은 공고가 없습니다"
        )
        found = {n: [d for d in ids if d in found[n]] for n in found}
    focus = ids if settled or intent == "find_notices" and narrowed and len(ids) <= SHOW else []

    known = {"intent": intent, "who": person.who}
    if again and ask_count < MAX_ASKS:
        result = Decision(
            "ask",
            found,
            ask=again,
            notes=notes,
            asked_fields=list(dict.fromkeys(before + again)),
            ask_count=ask_count + 1,
            focus=focus,
            shown=[
                d
                for n in unsure
                if spoken(catalog, [r for r in rows[n] if r not in lost[n]])
                for d in shown_of(catalog, found[n])
            ]
            if NOTICE in again
            else [],
            **known,
        )
        result.text = ask_text(catalog, result, conditions, rows, unsure, person, kinds)
        return result
    if WHAT in missing:  # 두 번 물어도 무엇이 궁금한지 모른다. 답할 것이 없다
        return Decision(
            "chat",
            found,
            text=f"무엇이 궁금하신지 알지 못해 답을 드리지 못했습니다. {EXAMPLE}",
            asked_fields=before,
            **known,
        )
    if NOTICE in missing:  # 두 번 물어도 어느 공고인지 모른다. 신청할 수 있는 공고부터 나눠 답한다
        for n in unsure:
            whole, live = len(found[n]), [d for d in found[n] if catalog.progress(d) != CLOSED]
            found[n] = (live or found[n])[:SHOW]
            notes.append(
                f"어느 공고인지 정하지 못해, 맞는 공고 {whole}개"
                + f" 가운데 {len(found[n])}개" * (len(found[n]) < whole)
                + "를 나눠 답합니다"
            )
        notes += closed_note(catalog, [d for n in found for d in found[n]], intent)
    return Decision(
        "answer",
        found,
        unknown=missing,
        notes=notes,
        asked_fields=before,
        focus=focus,
        shown=ids[:SHOW] if intent == "find_notices" else [],
        **known,
    )


# ---- 말


def josa(word, closed, opened):
    """받침이 있으면 closed, 없으면 opened. 한글로 끝나지 않으면 둘 다 적는다."""
    last = word[-1:]
    return (
        f"{closed}({opened})"
        if not "가" <= last <= "힣"
        else closed
        if (ord(last) - ord("가")) % 28
        else opened
    )


def day(text):
    return "{}년 {}월 {}일".format(*map(int, text.split("-")))


def span(first, last):
    """→ `2026년 12월 14~15일`. 해나 달이 같으면 한 번만 적는다."""
    (y, m, _), (y2, m2, d2) = (map(int, x.split("-")) for x in (first, last))
    return (
        day(first)
        if first == last
        else day(first)[:-1] + f"~{d2}일"
        if (y, m) == (y2, m2)
        else f"{day(first)}~{m2}월 {d2}일"
        if y == y2
        else f"{day(first)}~{day(last)}"
    )


def label(catalog, doc_id):
    notice, period = catalog.notices[doc_id], catalog.period(doc_id)
    name = re.sub(
        r"\s*\(\d{4}\.\d{1,2}\.\d{1,2}\.?\)\s*$", "", notice.name
    )  # 이름 끝의 공고일은 뒤에 다시 적는다
    return f"{name} ({day(notice.announced.isoformat())} 공고" + (
        f", {span(*period)} {catalog.progress(doc_id)})" if period else ")"
    )


def live_first(catalog, ids):
    return sorted(ids, key=lambda d: catalog.progress(d) == CLOSED)


def some_of(catalog, ids, most):
    return ", ".join(label(catalog, d) for d in ids[:most]) + (
        f" 외 {len(ids) - most}개" if len(ids) > most else ""
    )


def closed_note(catalog, ids, intent):
    if intent != "eligibility" or not ids or any(catalog.progress(d) != CLOSED for d in ids):
        return []
    return [
        "접수가 끝난 공고라 지금은 신청할 수 없습니다. 그 공고의 기준에 맞는지는 볼 수 있습니다"
    ]


def basis(catalog, ids, dropped, intent):
    """무엇으로 보고 답하는지"""
    notes = [f"기준으로 삼은 공고: {some_of(catalog, ids, SHOW)}"]
    if dropped:
        notes.append(
            f"조건에 함께 맞지만 접수가 끝나 뺀 공고: {some_of(catalog, dropped, 3)}. 이 공고를 물으신 것이면 말씀해 주세요"
        )
    return notes + closed_note(catalog, ids, intent)


def spoken(catalog, rows):
    """공고를 고르는 데 쓴 조건을 말하는 순서대로 적는다. 면적과 금액은 맞춰 보지 않으므로 적지 않는다."""
    words = {"이전": "지난 회차", "최근": "가장 새 회차"} | {
        w: f"{w}({catalog.as_of.year - n}년)" for w, n in YEARS_AGO.items()
    }
    return " ".join(
        dict.fromkeys(
            words.get(r["value"], r["value"]) for name in PICKS for r in rows if r["field"] == name
        )
    )


def place_notes(lost):
    names = ", ".join(dict.fromkeys(r["value"] for r in lost))
    return (
        [f"`{names}`{josa(names, '은', '는')} 공고 이름과 주택 목록에서 찾지 못했습니다"]
        if names
        else []
    )


def unchecked(catalog, rows):
    """찾은 공고를 보일 때, 맞춰 보지 않은 것을 적는다."""
    notes = []
    if homes := list(dict.fromkeys(HOME_ONLY[r["field"]] for r in rows if r["field"] in HOME_ONLY)):
        notes.append(
            f"말씀하신 {', '.join(homes)}{josa(homes[-1], '은', '는')} 아직 맞춰 보지 않았습니다. 공고마다 집을 확인해야 합니다"
        )
    if any(r["field"] == "region" for r in rows) and (
        blind := [d for d in catalog.notices if not catalog.supply[d]]
    ):
        why = "읽지 못했거나 평가용으로 떼어 둔" if catalog.hidden & set(blind) else "읽지 못한"
        notes.append(
            f"주택 목록을 {why} 공고 {len(blind)}개는 그 지역에 집이 있는지 확인하지 못했습니다"
        )
    return notes


def none_text(catalog, rows, empty, found, person):
    """맞는 공고가 없을 때. 공고한 때와 회차, 접수 상태를 빼고 다시 찾아 비슷한 공고를 보인다."""
    lines, today, whole = [], day(catalog.as_of.isoformat()), len(catalog.notices)
    for n in empty:
        lines.append(
            f"{today} 기준으로, 가지고 있는 공고 {whole}개에는 `{spoken(catalog, rows[n])}`에 맞는 공고가 없습니다."
        )
        dropped = [
            PICKS[f] for f in ("announced", "round", "status") if f in {r["field"] for r in rows[n]}
        ]
        near = catalog.choose(
            [
                (r["field"], r["value"])
                for r in rows[n]
                if r["field"] not in ("announced", "round", "status")
            ]
        )
        if near.doc_ids and not found[n] and (lost := not_found(catalog, near.doc_ids, rows[n])):
            lines += [
                note + "." for note in place_notes(lost)
            ]  # 다른 지역의 공고를 비슷하다고 보이지 않는다
        elif dropped and near.narrowed and near.doc_ids and not found[n]:
            ids = live_first(
                catalog, for_groups(catalog, published(catalog, near.doc_ids), person)[0]
            )
            lines += [f"{', '.join(dropped)} 조건을 빼고 찾으면 이런 공고가 있습니다."] + [
                f"- {label(catalog, d)}" for d in ids[:SHOW]
            ]
        lines += [note + "." for note in unchecked(catalog, rows[n])]
    return "\n".join(lines)


def shown_of(catalog, ids):
    """고르라고 보일 공고. 접수가 끝나지 않은 것을 앞세우고, 많으면 그것만 남긴다."""
    live = [d for d in ids if catalog.progress(d) != CLOSED]
    return live_first(catalog, ids)[:SHOW] if len(ids) <= SHOW or not live else live[:SHOW]


def notice_lines(catalog, ids, rows, intent):
    """고를 공고를 보인다. 접수가 끝나지 않은 것을 앞세우고, 많으면 줄인다."""
    lost = not_found(catalog, ids, rows)
    rows = [r for r in rows if r not in lost]
    said = {r["field"] for r in rows if r["field"] in PICKS}
    clues = (
        ("agency", "기관(SH, LH)"),
        ("category", "유형(행복주택, 청년 매입임대 등)"),
        ("complex", "단지 이름"),
        ("region", "지역"),
        ("round", "회차"),
    )
    clue = (
        ", ".join(word for name, word in clues if name not in said)
        + " 가운데 아는 것을 말씀해 주세요"
    )
    head = "어느 공고인지. " + "".join(note + ". " for note in place_notes(lost))
    if not said:
        return [head + clue]
    shown, live = shown_of(catalog, ids), [d for d in ids if catalog.progress(d) != CLOSED]
    lines = [head + f"`{spoken(catalog, rows)}`에 맞는 공고가 {len(ids)}개입니다"]
    if intent == "eligibility" and not live:
        lines[0] += ". 지금 접수 중이거나 접수를 앞둔 것은 없습니다"
    lines += [f"   - {label(catalog, d)}" for d in shown]
    if rest := [d for d in ids if d not in shown]:
        over = "접수가 끝난 " if all(catalog.progress(d) == CLOSED for d in rest) else ""
        lines.append(
            f"   이 밖에 {over}공고가 {len(rest)}개 더 있습니다. 찾으시는 것이 없으면 {clue}"
        )
    return lines


def words_for(person, kinds, asked, settled):
    """되묻는 항목 → 묻는 말. 유형과 계층에 따라 보는 것이 다르면 말도 다르다."""
    owner = "본인" if person.who == "본인" else CALLED[person.who]
    own_only = kinds and all(own_home_only(k, person.groups) for k in kinds)
    either = not person.groups and any(k in (None, "행복주택", "청년안심주택") for k in kinds)
    youth = (
        kinds
        and all(k in FOR_YOUTH or k == "청년안심주택" for k in kinds)
        and not person.groups & FAMILY_GROUPS
    )
    groups = (
        "대학생, 청년, 신혼·예비신혼부부 등"
        if kinds and set(kinds) == {"청년안심주택"}
        else "대학생, 청년, 신혼·예비신혼부부, 한부모가족, 만 65세 이상, 주거급여 수급자 등"
    )
    alone = person.single or "한부모가족" in person.groups
    happy_youth = (
        kinds and set(kinds) == {"행복주택"} and own_only
    )  # 대학생은 부모까지, 청년은 세대주일 때만 가족까지 본다
    commuting = "행복주택" in kinds and not person.groups - YOUTH_GROUPS
    parents, size = (
        "부모님의 소득" not in person.told,
        "과 가구원 수" * ("가구원 수" not in person.told),
    )
    family = "함께 사는 가족의 소득과 가구원 수도 함께"
    head = (
        ""
        if "혼자 사는 것" in person.told
        else f". 세대주이면 {family}"
        if "세대주 여부" in person.told
        else f"과 세대주이신지. 세대주이면 {family}"
    )
    each = ". 맞벌이면 두 분의 소득을 따로" * (person.married or bool(person.groups & COUPLE))
    return {
        COMPARE_WITH: "어느 공고와 견줄지(공고 이름이나 회차)",
        COMPARE_ON: "무엇을 견줄지(보증금과 임대료, 공급 호수, 신청 기간 등)",
        WHAT: ("이 공고의 무엇이 궁금하신지" if settled else "어느 공고의 무엇이 궁금하신지")
        + "(신청 자격, 보증금과 임대료, 신청 기간 등)",
        REGION: "찾으시는 지역(자치구)",
        AGE: "나이"
        + ". 대학생이나 취업준비생이면 그것도 함께" * bool(kinds and set(kinds) <= FOR_YOUTH),
        GROUP: f"어디에 해당하시는지({groups})",
        HOUSING: f"{owner} 이름으로 된 집이 있는지"
        if own_only
        else f"{owner} 이름으로 된 집이 있는지, 함께 사는 가족에게 집이 있는지"
        if either
        else (f"{owner}{josa(owner, '과', '와')}" if alone else "배우자와")
        + " 주민등록등본에 함께 있는 가족까지 모두 집이 없는지",
        RESIDENCE: "지금 사시는 곳(시·구까지)"
        + ". 학교나 직장이 다른 지역이면 그곳도 함께" * commuting,
        MARITAL: "결혼하셨는지",
        MARRIED_ON: "결혼할 예정이 있으신지"
        if person.single
        else "혼인신고를 한 날짜(결혼할 예정이면 예정이라고)",
        CHILDREN: "자녀가 태어난 때(연월일)"
        if person.kids_undated or "한부모가족" in person.groups
        else "자녀의 수와 나이(배 속의 아이도 포함)",
        INCOME: f"{owner}{josa(owner, '과', '와') + ' 부모님' if parents else ''}의 한 달 소득(세전{', 따로 사셔도' * parents}){size}"
        if happy_youth and "대학생" in person.groups
        else f"{owner}의 한 달 소득(세전){head}"
        if happy_youth
        else f"{owner}의 한 달 소득(세전){'과 부모님의 한 달 소득(따로 사셔도)' * parents}. 생계·의료·주거급여를 받거나 차상위계층, 지원대상 한부모가족이면 그것도 함께"
        if youth
        else "한 달 소득(세전, 함께 사는 가족을 합쳐서)" + size + each,
        ASSETS: ("본인과 부모님의 " if own_only and "대학생" in person.groups else "")
        + "총자산(집, 땅, 예금 등에서 빚을 뺀 것)과 자동차 값",
        SAVINGS: "청약통장에 넣은 횟수(통장이 없으면 없다고)",
        SPOUSE_INCOME: "배우자의 한 달 소득(세전, 없으면 없다고)",
        MEMBERS: "자녀까지 넣은 가구원 수",
        EARNERS: "두 분이 모두 버시는지(맞벌이인지)",
    }


def ask_text(catalog, decision, conditions, rows, unsure, person, kinds):
    """되묻는 말. 정해진 꼴로만 쓴다."""
    intent, asked = conditions["intent"], set(conditions["asked"])
    words = words_for(person, kinds, asked, bool(decision.focus))
    items = []
    for name in decision.ask:
        items += (
            [notice_lines(catalog, decision.doc_ids[n], rows[n], intent) for n in unsure]
            if name == NOTICE
            else [[words[name]]]
        )
    personal = [n for n in decision.ask if n in ONCE and n != REGION]
    lines = [n if n.endswith(".") else n + "." for n in decision.notes]
    if WHAT in decision.ask and conditions["applicant"]:
        texts = list(
            dict.fromkeys(r.get("source_text") or r["value"] for r in conditions["applicant"])
        )  # 앞에서 말한 것은 값만 남아 있다
        lines.append(
            f"말씀하신 조건은 확인했습니다({', '.join(t for t in texts if not any(t != other and t in other for other in texts))})."
        )
    lines += [""] * bool(lines) + [
        "아래를 알려 주시면 정확히 답할 수 있습니다." + " 한 번에 적어 주세요." * (len(items) > 1)
    ]
    if personal and person.who != "본인":
        lines[-1] += f" {CALLED[person.who]} 기준으로 말씀해 주세요."
    for number, item in enumerate(items, 1):
        lines += [f"{number}. {item[0]}" if len(items) > 1 else f"- {item[0]}"] + item[1:]
    more = []
    if (
        NOTICE in decision.ask
        and "보증금과 임대료" in asked
        and not person.groups
        and {catalog.notices[d].series[1] for n in unsure for d in decision.doc_ids[n]}
        & set(MANY_GROUPS)
    ):
        more.append(
            "대학생, 청년, 신혼부부, 고령자처럼 어디에 해당하시는지도 함께 말씀하시면 그 금액만 골라 답합니다."
        )
    if personal:
        more.append(
            "모르거나 말하기 어려우면 `모름`이라고 적으셔도 됩니다. 그때는 경우를 나눠 알려 드립니다."
        )
    return "\n".join(lines + [""] * bool(more) + more)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("question")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, help="기준일. 접수가 끝났는지를 정한다. 기본은 오늘"
    )
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    from notice_rag.understand import make_client, understand  # 정하는 일과 시험에는 필요 없다

    result = decide(
        args.question,
        understand(make_client(args.env_file), args.question),
        Catalog(as_of=args.as_of),
    )
    print(f"[{result.action}]", result.text or "\n".join(result.notes))


if __name__ == "__main__":
    main()
