"""演示模式的意图识别和信息抽取：全部是关键词和正则，不调用大模型。"""

import json
import re
from datetime import date, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data" / "airline"
AIRPORTS = json.loads((DATA / "airports_zh.json").read_text(encoding="utf-8"))
ROUTES = {number: (f["origin"], f["destination"])
          for number, f in json.loads((DATA / "flights.json").read_text(encoding="utf-8")).items()}
CITY = {code: a["city_zh"] for code, a in AIRPORTS.items()}

_ORDER_ID = re.compile(r"(?<![A-Z0-9])(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6}(?![A-Z0-9])")
_FLIGHT = re.compile(r"(?<![A-Z0-9])WD\d{3}(?![A-Z0-9])")
_TOPIC = re.compile(r"行李|托运|保险|退|取消|改签|变更|补偿|赔|延误|宠物|猫|狗|婴儿|宝宝|儿童|孩子|怀孕|孕妇|充电宝|"
                    r"电池|液体|值机|登机|选座|座位|会员|支付|付款|乘客|几个人|几位|餐|轮椅|证件|护照|无线网|带上飞机")
_ASKING = re.compile(r"规则|规定|政策|条件|标准|额度|要求|多少|几|多久|多大|能不能|能否|可以|可否|怎么|如何|哪些|什么|吗|[?？]")
_ACTING = re.compile(r"帮我|给我|替我|我要|我想(退|订|取消|买|改)|帮忙")
_CANCEL = re.compile(r"退票|退掉|退了|退订|取消|退款")
_ORDERS = re.compile(r"订单|我的行程|余额|会员等级|改签|升舱|改期|加.{0,4}行李|改.{0,4}乘客")
_BOOK = re.compile(r"预订|订.{0,12}(票|航班|个|一|舱|WD)|买.{0,6}票|就订|我要订|帮我订", re.I)
_FLIGHTS = re.compile(r"航班|机票|直飞|中转|飞往|飞到|飞")
_SMALL_TALK = re.compile(r"^(你好|您好|hi|hello|在吗|你是谁|你能做什么|帮助|help)", re.I)
_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5}


def is_policy_question(text: str) -> bool:
    return bool(_TOPIC.search(text) and _ASKING.search(text) and not _ACTING.search(text) and not order_ids(text))


def choose_agent(text: str, active: str) -> str:
    """只在 5 个业务 Agent 里选。转人工由总控的规则单独判断。"""
    if _SMALL_TALK.search(text.strip()):
        return "flight_search_agent"
    if is_policy_question(text):
        return "policy_agent"
    if active == "cancel_refund_agent" and order_ids(text) and not re.search(r"查|看", text):
        return active
    if _CANCEL.search(text):
        return "cancel_refund_agent"
    if _BOOK.search(text) and not _ORDERS.search(text):
        return "booking_agent"
    if _ORDERS.search(text) or order_ids(text):
        return "reservation_agent"
    if _FLIGHTS.search(text) or len(airports(text)) == 2:
        return "booking_agent" if active == "booking_agent" and not re.search(r"查|有哪些|有没有", text) else "flight_search_agent"
    if active == "flight_search_agent" and (cabin(text) or flight_number(text)):
        return "booking_agent"
    if active in ("flight_search_agent", "booking_agent", "reservation_agent", "cancel_refund_agent"):
        return active
    return "policy_agent" if active == "policy_agent" or _TOPIC.search(text) else "flight_search_agent"


# ------------------------------------------------------------------ 信息抽取
def order_ids(text: str) -> list[str]:
    return _ORDER_ID.findall(text.upper())


def flight_number(text: str) -> str | None:
    found = _FLIGHT.findall(text.upper())
    return found[-1] if found else None


def airports(text: str) -> list[str]:
    """按出现顺序返回机场代码，"去西雅图，从纽约出发" 会换成纽约在前。"""
    found = []
    for code, a in AIRPORTS.items():
        for name in (code, a["city"], a["city_zh"]):
            for m in re.finditer(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", text, re.I):
                found.append((m.start(), code))
    found.sort()
    codes = list(dict.fromkeys(code for _, code in found))
    if len(codes) == 2:
        second = next(pos for pos, code in found if code == codes[1])
        if re.search(r"从\s*$", text[:second]):
            codes.reverse()
    return codes


def travel_date(text: str, today: date) -> str | None:
    if m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text):
        return _iso(*map(int, m.groups()))
    if m := re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", text):
        month, day = map(int, m.groups())
        found = _iso(today.year, month, day)
        return _iso(today.year + 1, month, day) if found and found < today.isoformat() else found
    if m := re.search(r"(\d{1,2}|[一两二三四五])\s*天[之以]?后", text):
        return (today + timedelta(days=_number(m[1]))).isoformat()
    for word, days in (("大后天", 3), ("后天", 2), ("明天", 1), ("今天", 0)):
        if word in text:
            return (today + timedelta(days=days)).isoformat()
    if m := re.search(r"(下)?(?:周|星期|礼拜)([一二三四五六日天])", text):
        weekday = "一二三四五六日".index(m[2].replace("天", "日"))
        monday = today - timedelta(days=today.weekday())
        day = monday + timedelta(days=weekday + (7 if m[1] else 0))
        return (day if day >= today else day + timedelta(days=7)).isoformat()
    return None


def cabin(text: str) -> str | None:
    if "基础经济" in text:
        return "basic_economy"
    if "商务" in text:
        return "business"
    return "economy" if "经济" in text else None


def insurance(text: str) -> str | None:
    if "保险" not in text:
        return None
    return "no" if re.search(r"(不|别|没|无).{0,3}保险", text) else "yes"


def bags(text: str) -> int | None:
    m = re.search(r"(\d|[一两二三四五])\s*件", text)
    return _number(m[1]) if m else None


def payment(text: str) -> str | None:
    return "gift_card" if "礼品卡" in text else "credit_card" if "信用卡" in text else None


def ordinal(text: str) -> int | None:
    """"第二个" → 1，"就这个" → 0。"""
    if m := re.search(r"第\s*(\d|[一二三四五])\s*(个|班|趟)", text):
        return _number(m[1]) - 1
    return 0 if re.search(r"这个|这班|这趟|就它", text) else None


def group_size(text: str) -> int:
    m = re.search(r"(\d|[一两二三四五])\s*(个人|位|张票|张)", text)
    return _number(m[1]) if m else 1


def cancel_reason(text: str) -> str | None:
    for reason, pattern in (
            ("airline_cancelled", r"(航司|航空公司).{0,4}取消|航班.{0,3}被?取消"),
            ("weather", r"天气|台风|暴雨|暴雪|大雾"),
            ("health", r"生病|病了|身体|健康|住院|不舒服"),
            ("change_of_plan", r"(行程|计划|安排|时间).{0,4}(变|改|冲突)|有变|不去了|不想去|去不了|临时有事"),
            ("other", r"其他原因|其它原因")):
        if re.search(pattern, text):
            return reason
    return None


def _number(text: str) -> int:
    return _DIGITS.get(text) or int(text)


def _iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None
