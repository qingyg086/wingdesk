"""演示模式的预设回复模型：不调用任何大模型，按关键词决定下一步，用固定模板写回复。

它实现 LangChain 的聊天模型接口，直接替换通义千问，所以图编排、工具权限、确认卡片、
MCP 调用和数据库事务走的都是正式代码。回复里的航班、价格、订单和拒绝原因全部来自工具结果。

模型本身不保存状态，每一步都从消息历史推导，后端重启后会话可以继续。
支持的流程：查航班、订票、查订单、退票、政策问答、转人工。其余请求返回使用说明。
"""

import asyncio
import json
import re
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableLambda

from agents.orchestrator import explicit_human_request
from core import clock, timetable
from core.policy_rules import ancillary_fees, expected_nonfree
from demo import intent
from demo.retriever import tokens
from demo.topics import sections_for

CABIN = {"basic_economy": "基础经济舱", "economy": "经济舱", "business": "商务舱"}
TIER = {"regular": "普通会员", "silver": "银卡会员", "gold": "金卡会员"}
CHUNK_CHARS, CHUNK_SECONDS = 3, 0.012       # 分段输出，便于看到流式效果
HELP = """当前是演示模式，回复由预设规则生成，只支持固定流程。你可以试试：

- 后天北京到上海有哪些直飞航班
- 帮我订后天从纽约到西雅图的经济舱
- 帮我查一下我名下都有哪些订单
- 帮我退掉订单 WD003A，行程有变
- 基础经济舱的票可以退吗？"""
REFUSALS = {
    "not eligible for cancellation": "这张订单下单已超过 24 小时，航班没有被航司取消，也不是商务舱，并且没有符合条件的保险理由。",
    "already departed": "行程中已有航段起飞，线上不能退票，需要转人工处理。",
    "reservation is cancelled": "这张订单之前已经取消，不能重复退票。",
    "not enough seats": "所选航班的余座不足。",
    "seats no longer available": "所选航班的余座刚刚售完。",
    "not enough balance": "礼品卡余额不足，可以改用信用卡支付。",
    "payment amount": "票价刚刚有变动，请重新下单。",
}


class DemoChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "wingdesk-demo"

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        """总控路由用。从路由提示里取出当前 Agent 和用户最新一句话。"""
        def decide(messages):
            text = messages[-1].content
            active = re.search(r"当前处理中的 Agent：(\w+)", text)[1]
            latest = text.rsplit("\n\n请决定由哪个 Agent", 1)[0].rsplit("用户：", 1)[-1]
            allowed = schema.model_fields["target"].annotation.__args__
            human = "human_handoff" in allowed and explicit_human_request(latest)
            target = "human_handoff" if human else intent.choose_agent(latest, active)
            return schema(target=target, reason="演示模式：按关键词路由")
        return RunnableLambda(decide)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=respond(messages))])

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        message = await asyncio.to_thread(respond, messages)
        if message.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[
                {"name": c["name"], "args": json.dumps(c["args"], ensure_ascii=False), "id": c["id"], "index": i}
                for i, c in enumerate(message.tool_calls)]))
            return
        for i in range(0, len(message.content), CHUNK_CHARS):
            chunk = ChatGenerationChunk(message=AIMessageChunk(content=message.content[i:i + CHUNK_CHARS]))
            if run_manager:
                await run_manager.on_llm_new_token(chunk.text, chunk=chunk)
            yield chunk
            await asyncio.sleep(CHUNK_SECONDS)


# ------------------------------------------------------------------ 消息历史
def call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"demo_{uuid4().hex}"}])


def say(text: str) -> AIMessage:
    return AIMessage(content=text)


def _text(content) -> str:
    return content if isinstance(content, str) else "".join(
        p.get("text", "") if isinstance(p, dict) else str(p) for p in content or [])


def _parse(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


class History:
    """消息历史的只读视图。

    said     和当前任务有关的用户原话，新的在前（含确认卡片上填写的修改意见，不含政策提问）
    results  最后一条用户消息之后的工具结果；用户改了卡片时，只算修改之后的结果
    """

    def __init__(self, messages, write_tool: str | None = None):
        calls = {c["id"]: c for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
        self.said: list[str] = []
        self.results: list[tuple[str, dict, object]] = []
        self.last_search: tuple[dict, list] | None = None
        self.outcome = None                    # 本轮写操作的结果（未确认时为 None）
        self.feedback: str | None = None       # 本轮拒绝卡片时填写的内容
        finished = False
        for m in messages:
            if isinstance(m, HumanMessage):
                if finished:
                    self.said, self.last_search, finished = [], None, False
                text = _text(m.content)
                if not intent.is_policy_question(text):
                    # Bind an ordinal to the results visible when the user spoke. A later
                    # availability recheck can return a shorter list or a different order.
                    index = intent.ordinal(text)
                    if (self.last_search and index is not None and not intent.flight_number(text)
                            and len(intent.airports(text)) < 2):
                        options = self.last_search[1]
                        if 0 <= index < len(options) and isinstance(options[index], dict):
                            text += " " + options[index]["flight_number"]
                    self.said.insert(0, text)
                self.results, self.outcome, self.feedback = [], None, None
            elif isinstance(m, ToolMessage) and m.tool_call_id in calls:
                name, args = calls[m.tool_call_id]["name"], calls[m.tool_call_id]["args"]
                raw = _text(m.content)
                if name == write_tool and raw.startswith("用户未确认"):
                    self.feedback = raw.partition("用户的反馈：")[2]
                    self.said.insert(0, self.feedback)
                    self.results = []
                    continue
                value = _parse(raw)
                self.results.append((name, args, value))
                if name == write_tool:
                    self.outcome, finished = value, True
                if name in ("search_direct_flight", "search_onestop_flight") and value:
                    self.last_search = (args, value)

    def result(self, name: str, **args):
        """本轮调用过的工具结果，没有则为 None。"""
        return next((value for n, a, value in reversed(self.results)
                     if n == name and all(a.get(k) == v for k, v in args.items())), None)

    def first(self, extract):
        """从最近的一句话往前找，返回第一个抽到的信息。"""
        return next((v for text in self.said if (v := extract(text)) not in (None, [])), None)

    @property
    def latest(self) -> str:
        return self.said[0] if self.said else ""


def respond(messages) -> AIMessage:
    system = _text(messages[0].content)
    if system.startswith("你是航空政策证据审核员"):
        return _select_policy(json.loads(messages[-1].content))
    if system.startswith("独立核对航空政策回答计划"):
        return say('{"approved":true}')
    role = re.search(r"当前担任【(.+?)】", system)
    handler = {"航班查询专员": _search, "订票专员": _book, "订单管理专员": _orders,
               "退票与补偿专员": _cancel, "人工转接": _handoff}.get(role[1] if role else "")
    return handler(messages) if handler else say(HELP)


# ------------------------------------------------------------------ 航班查询
def _route(h: History):
    for text in h.said:
        if len(pair := intent.airports(text)) == 2:
            return pair
        if number := intent.flight_number(text):
            return intent.ROUTES.get(number)


def _today(origin):
    return (clock.now() + clock.BEIJING_OFFSET).date() if timetable.domestic(origin) else clock.today()


def _date(h: History):
    route = _route(h)
    today = _today(route[0]) if route else clock.today()
    return h.first(lambda t: intent.travel_date(t, today))


def _time(text: str) -> str:
    return text[:5] + ("（次日）" if text.endswith("+1") else "")


def _flight_table(options: list) -> str:
    rows = ["| 航班 | 起飞 | 到达 | 基础经济舱 | 经济舱 | 商务舱 |", "|---|---|---|---|---|---|"]
    for index, option in enumerate(options, 1):
        for f in option if isinstance(option, list) else [option]:
            fares = " | ".join(f"${f['prices'][c]}（余 {f['available_seats'][c]}）" for c in CABIN)
            if "time_zone" in f:
                dep = f["origin_name"].replace("国际机场", "").removesuffix("机场")
                arr = f["destination_name"].replace("国际机场", "").removesuffix("机场")
                rows.append(f"| {index}. {f['flight_number']} · {f['aircraft']} | "
                            f"{_time(f['departure_time'])} {dep} {f['origin_terminal']} | "
                            f"{_time(f['arrival_time'])} {arr} {f['destination_terminal']} | {fares} |")
                continue
            rows.append(f"| {f['flight_number']} {intent.CITY[f['origin']]} → {intent.CITY[f['destination']]} | "
                        f"{_time(f['scheduled_departure_time_est'])} | {_time(f['scheduled_arrival_time_est'])} | {fares} |")
    return "\n".join(rows)


def _no_flights(origin: str, destination: str, day: str) -> str:
    hint = "当天的航班已停止售票，请换一个日期。" if day <= _today(origin).isoformat() else "可以换一个日期或航线再试。"
    return f"{day} 从{intent.CITY[origin]}到{intent.CITY[destination]}没有可预订的航班。{hint}"


def _ask_route(route, day) -> AIMessage:
    if not route:
        cities = "、".join(f"{name} {code}" for code, name in intent.CITY.items() if code in intent.AIRPORTS)
        return say(f"请告诉我出发城市和到达城市。演示数据覆盖：{cities}。")
    return say(f"你想哪天从{intent.CITY[route[0]]}飞往{intent.CITY[route[1]]}？可以说「后天」或具体日期。")


def _search(messages) -> AIMessage:
    h = History(messages)
    number = intent.flight_number(h.latest)
    if number and number not in intent.ROUTES:
        return say(f"时刻表里没有 {number}，请核对航班号。")
    if not (number or intent.airports(h.latest) or intent.travel_date(h.latest, clock.today())
            or re.search(r"航班|机票|飞|中转|转机", h.latest)):
        return say(HELP)
    route, day = _route(h), _date(h)
    if not (route and day):
        return _ask_route(route, day)
    origin, destination = route
    where = {"origin": origin, "destination": destination, "date": day}
    onestop_only = bool(re.search(r"中转|转机", h.latest))
    if number and not onestop_only:
        where["flight_number"] = number
    direct = None if onestop_only else h.result("search_direct_flight", **where)
    if direct is None and not onestop_only:
        return call("search_direct_flight", **where)
    zone = "北京时间" if timetable.domestic(origin) else "美国东部时间"
    if number and not onestop_only and not direct:
        return say(f"{day} 在这条航线上没有可订的 {number}。")
    if direct:
        return say(f"{day} 从{intent.CITY[origin]}到{intent.CITY[destination]}有 {len(direct)} 个直飞航班"
                   f"（{zone}，美元）：\n\n{_flight_table(direct)}\n\n"
                   f"想订的话，直接说「帮我订 {direct[0]['flight_number']} 经济舱」。")
    onestop = h.result("search_onestop_flight", **where)
    if onestop is None:
        return call("search_onestop_flight", **where)
    if not onestop:
        return say(_no_flights(origin, destination, day))
    lead = "" if onestop_only else "没有可预订的直飞航班，"
    return say(f"{day} 从{intent.CITY[origin]}到{intent.CITY[destination]}{lead}找到 {len(onestop)} 个一次中转方案"
               f"（{zone}，美元）：\n\n{_flight_table(onestop)}\n\n演示模式只支持预订直飞航班。")


# ------------------------------------------------------------------ 订票
def _book(messages) -> AIMessage:
    h = History(messages, "book_reservation")
    if h.outcome is not None:
        return _booked(h.outcome)
    today = clock.today()
    if h.feedback is not None and not any((
            intent.cabin(h.feedback), intent.travel_date(h.feedback, today), intent.flight_number(h.feedback),
            intent.insurance(h.feedback), intent.bags(h.feedback) is not None, intent.payment(h.feedback),
            len(intent.airports(h.feedback)) == 2)):
        return say("好的，这张机票没有预订。想换日期、舱位或支付方式，直接告诉我就可以。")
    if h.first(lambda t: n if (n := intent.group_size(t)) > 1 else None):
        return say("演示模式只支持为登录旅客本人订一张票。你可以说「帮我订后天从纽约到西雅图的经济舱」。")

    number, route = _wanted_flight(h)
    day = _date(h) or (h.last_search[0]["date"] if h.last_search else None)
    if number and not route:
        return say(f"时刻表里没有 {number}，请核对航班号。")
    if not (route and day):
        return _ask_route(route, day)

    origin, destination = route
    where = {"origin": origin, "destination": destination, "date": day}
    if number:
        where["flight_number"] = number
    flights = h.result("search_direct_flight", **where)
    if flights is None:
        return call("search_direct_flight", **where)
    if number and not flights:
        return say(f"{day} 在这条航线上没有可订的 {number}。")
    if not flights:
        return say(_no_flights(origin, destination, day) + "演示模式只支持预订直飞航班。")
    if not number and len(flights) > 1:
        return say(f"{day} 有多班直飞，请告诉我航班号或第几班（北京时间，美元）。\n\n{_flight_table(flights)}")
    flight = flights[0]
    cabin = h.first(intent.cabin)
    if not cabin:
        return say(f"{day} 的 {flight['flight_number']} 可以预订，你想坐哪个舱位？\n\n{_flight_table([flight])}")

    user = h.result("get_user_details")
    if user is None:
        return call("get_user_details")
    total_bags, insured = h.first(intent.bags) or 0, h.first(intent.insurance) or "no"
    paid_bags = expected_nonfree(total_bags, user["membership"], cabin, 1)
    expression = f"{flight['prices'][cabin]} + {ancillary_fees(paid_bags, 1, insured == 'yes')}"
    total = h.result("calculate", expression=expression)
    if total is None:
        return call("calculate", expression=expression)
    source = h.first(intent.payment) or "credit_card"
    methods = [p for p in user["payment_methods"].values() if p["source"] == source]
    if not methods:
        return say("账户里没有这种支付方式，请换一种。")
    passenger = user["saved_passengers"][0]
    return call("book_reservation", origin=flight["origin"], destination=flight["destination"],
                flight_type="one_way", cabin=cabin,
                flights=[{"flight_number": flight["flight_number"], "date": day}], passengers=[passenger],
                payment_methods=[{"payment_id": methods[0]["id"], "amount": int(float(total))}],
                total_baggages=total_bags, nonfree_baggages=paid_bags, insurance=insured)


def _wanted_flight(h: History):
    """返回 (航班号, 航线)。航班号、「就这个」和城市名都可能指定航班，以最近一次说的为准。"""
    searched = h.last_search[0] if h.last_search else None
    for text in h.said:
        if number := intent.flight_number(text):
            pair = intent.airports(text)
            return number, pair if len(pair) == 2 else intent.ROUTES.get(number)
        if len(pair := intent.airports(text)) == 2:
            return None, pair
    return None, (searched["origin"], searched["destination"]) if searched else None


def _booked(outcome) -> AIMessage:
    if not isinstance(outcome, dict):
        return say(f"预订没有成功，没有扣款，也没有生成订单。{_reason(outcome)}")
    leg, passenger = outcome["flights"][0], outcome["passengers"][0]
    paid = sum(p["amount"] for p in outcome["payment_history"])
    return say(f"预订成功，订单号 **{outcome['reservation_id']}**。\n\n"
               f"- 航班：{leg['flight_number']}，{intent.CITY[outcome['origin']]} → {intent.CITY[outcome['destination']]}\n"
               f"- 日期：{leg['date']}\n- 舱位：{CABIN[outcome['cabin']]}\n"
               f"- 乘客：{passenger['first_name']} {passenger['last_name']}\n- 支付：${paid}\n\n"
               "订单已写入数据库，可以说「帮我查一下我名下都有哪些订单」核对。")


def _reason(outcome) -> str:
    text = str(outcome)
    return next((zh for key, zh in REFUSALS.items() if key in text), f"系统返回：{text}")


# ------------------------------------------------------------------ 订单与退票
def _load_orders(h: History, wanted: list[str]):
    """逐个查询订单。返回 (下一步工具调用, 订单列表)。"""
    orders = []
    for rid in wanted:
        order = h.result("get_reservation_details", reservation_id=rid)
        if order is None:
            return call("get_reservation_details", reservation_id=rid), []
        if isinstance(order, dict):
            orders.append(order)
    return None, orders


def _order_table(orders: list[dict]) -> str:
    rows = ["| 订单号 | 行程 | 日期 | 舱位 | 保险 | 下单时间 | 状态 |", "|---|---|---|---|---|---|---|"]
    for o in orders:
        legs = "、".join(f["flight_number"] for f in o["flights"])
        rows.append(f"| {o['reservation_id']} | {legs} {intent.CITY[o['origin']]} → {intent.CITY[o['destination']]} | "
                    f"{o['flights'][0]['date']} | {CABIN[o['cabin']]} | {'有' if o['insurance'] == 'yes' else '无'} | "
                    f"{o['created_at'][:16].replace('T', ' ')} | {'已取消' if o['status'] == 'cancelled' else '有效'} |")
    return "\n".join(rows)


def _orders(messages) -> AIMessage:
    h = History(messages)
    user = h.result("get_user_details")
    if user is None:
        return call("get_user_details")
    if re.search(r"余额|会员等级|支付方式|礼品卡", h.latest):
        cards = "\n".join(f"- 信用卡：尾号 {p['last_four']}" if p["source"] == "credit_card"
                          else f"- {'礼品卡' if p['source'] == 'gift_card' else '旅行代金券'}：余额 ${p['amount']}"
                          for p in user["payment_methods"].values())
        return say(f"你是{TIER[user['membership']]}，已登记的支付方式：\n\n{cards}")
    asked = intent.order_ids(h.latest)
    wanted = [r for r in user["reservations"] if r in asked] if asked else user["reservations"][-8:]
    if not wanted:
        return say(f"你名下没有订单 {asked[0]}。只能查询本人名下的订单。" if asked else "你名下还没有订单。")
    step, orders = _load_orders(h, wanted)
    if step:
        return step
    changing = re.search(r"改签|升舱|改期|行李|乘客", h.latest)
    tail = "演示模式的预设流程不含改签、升舱、行李和乘客修改。" if changing else "想退票的话，直接告诉我订单号和原因。"
    return say(f"查到 {len(orders)} 张订单：\n\n{_order_table(orders)}\n\n{tail}")


def _cancel(messages) -> AIMessage:
    h = History(messages, "cancel_reservation")
    if h.outcome is not None:
        return _cancelled(h)
    if h.feedback is not None:
        return say("好的，没有退票，订单保持不变。")
    user = h.result("get_user_details")
    if user is None:
        return call("get_user_details")
    asked = h.first(intent.order_ids)
    if asked and asked[-1] not in user["reservations"]:
        return say(f"你名下没有订单 {asked[-1]}。只能办理本人名下的订单。")
    step, orders = _load_orders(h, asked[-1:] if asked else user["reservations"][-8:])
    if step:
        return step
    if not asked:
        return say(f"你想退哪一张？请告诉我订单号和退票原因。\n\n{_order_table(orders)}")
    reason = h.first(intent.cancel_reason)
    if not reason:
        return say(f"可以，请问订单 {asked[-1]} 的退票原因是什么？")
    # 这里故意不判断是否符合退票条件，直接提交，用来展示后端会独立校验规则。
    return call("cancel_reservation", reservation_id=asked[-1], reason=reason)


def _cancelled(h: History) -> AIMessage:
    if isinstance(h.outcome, dict):
        refund = -sum(p["amount"] for p in h.outcome["payment_history"] if p["amount"] < 0)
        return say(f"订单 **{h.outcome['reservation_id']}** 已取消，${refund} 会按原支付方式退回。\n\n"
                   "这张订单符合退票条件，后端校验通过后才写入数据库。")
    return say(f"这次退票被后端拒绝，订单没有任何改动。\n\n原因：{_reason(h.outcome)}\n\n"
               "演示模型没有预先判断资格，而是直接提交了申请。拒绝来自后端的规则校验，"
               "说明即使模型判断错误，违规退票也无法写入数据库。")


# ------------------------------------------------------------------ 转人工与政策
def _handoff(messages) -> AIMessage:
    h = History(messages)
    if h.result("transfer_to_human_agents") is None:
        return call("transfer_to_human_agents", summary=f"用户要求人工客服：{h.latest[:80]}")
    return say("已为你登记转接人工客服。这里是演示环境，没有真实客服接入。")


def _select_policy(request: dict) -> AIMessage:
    """从检索结果里选小节。输出格式与正式模型相同，由 agents/policy.py 渲染条款原文。"""
    query, candidates = request["query"], request["candidates"]
    latest = query.rsplit("补充：", 1)[-1]
    if re.search(r"兽医|每.*磅|每公斤.*美元|电子烟|汇率", latest):
        return say('{"behavior":"unknown"}')
    asks_usage = "充电宝" in latest and re.search(r"飞行|机上|途中|飞到一半", latest) and re.search(r"使用|充电|供电", latest.replace("充电宝", ""))
    if asks_usage and not re.search(r"随身|携带|托运", latest):
        return say('{"behavior":"unknown"}')
    if re.search(r"行李.*(几件|多少件|额度)", latest) and not re.search(r"随身|手提|登机箱|托运|免费", latest):
        return say('{"behavior":"clarify","question":"baggage_type"}')
    if re.search(r"赔偿|补偿", latest) and not re.search(r"延误|晚点|取消|行李|航班|破损|丢失", latest):
        return say('{"behavior":"clarify","question":"compensation_type"}')
    wanted = {f"{source}#{section}" for source, section in sections_for(query)}
    chosen = [i for i, c in enumerate(candidates) if c["citation"] in wanted]
    if chosen:
        partial = asks_usage or re.search(r"学生.*折|打几折", latest)
        return say(json.dumps({"behavior": "partial" if partial else "answer", "sources": chosen}))
    terms = set(tokens(latest))
    overlap = len(terms & set(tokens(candidates[0]["text"]))) / max(1, len(terms))
    # 没有收录的问法只给出最接近的一节，并提示资料可能不完整。
    decision = {"behavior": "partial", "sources": [0]} if overlap >= 0.25 else {"behavior": "unknown", "sources": []}
    return say(json.dumps(decision))
