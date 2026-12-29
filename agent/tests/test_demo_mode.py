"""演示模式：预设回复模型接正式的图、MCP 子进程和数据库，核对每条演示流程。"""

import json
from datetime import date

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

import tools.vector_tool as vector_tool
from agents.orchestrator import BusinessRouteDecision, RouteDecision
from core import demo
from core.llm import get_llm
from core.workflow.graph_manager import AgentGraphManager
from core.workflow.runner import run_turn
from demo import intent, setup
from demo.model import DemoChatModel
from test_graph import RIVER, World

TODAY = date(2026, 4, 15)           # 测试使用固定时钟，星期三


class DemoWorld(World):
    def __init__(self):
        super().__init__()
        self.llm = DemoChatModel()

    async def __aenter__(self):
        await super().__aenter__()
        tools = {t.name: t for t in self.reg.get_tools()}
        self.graph = AgentGraphManager(tools=tools, llm=self.llm,
                                       local_tools={"query_vector_db": vector_tool.query_vector_db}).build_graph()
        return self

    async def say(self, text, session="s1", **kwargs):
        return await run_turn(self.graph, RIVER, session, text, **kwargs)

    async def approve(self, turn, session="s1"):
        return await self.say("确认", session, confirm=True, operation_id=turn.confirm["operation_id"])

    def order(self, rid):
        return json.loads(self.db.get_reservation_details(rid))


@pytest.fixture()
def demo_on(monkeypatch):
    monkeypatch.setenv(demo.ENV_KEY, "1")


def test_off_by_default(monkeypatch):
    monkeypatch.delenv(demo.ENV_KEY, raising=False)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test")
    get_llm.cache_clear()
    assert demo.public_info() is None
    assert not isinstance(get_llm(), DemoChatModel)
    get_llm.cache_clear()


def test_model_is_replaced_when_enabled(demo_on):
    get_llm.cache_clear()
    assert isinstance(get_llm(), DemoChatModel)
    get_llm.cache_clear()


@pytest.mark.asyncio
async def test_search_then_book_writes_a_real_order(rw, demo_on):
    async with DemoWorld() as w:
        before = w.reservations(RIVER)
        turn = await w.say("后天从纽约 JFK 飞西雅图 SEA 有哪些直飞航班？")
        assert turn.route == ["orchestrator", "flight_search_agent"]
        assert "WD101" in turn.text and "$162" in turn.text

        turn = await w.say("帮我订这个")
        assert turn.route[-1] == "booking_agent" and "哪个舱位" in turn.text and not turn.confirm
        turn = await w.say("经济舱")
        assert turn.confirm["action"] == "book_reservation"
        assert turn.confirm["args"]["flights"] == [{"flight_number": "WD101", "date": "2026-04-17"}]
        assert w.reservations(RIVER) == before

        turn = await w.approve(turn)
        new = [r for r in w.reservations(RIVER) if r not in before]
        assert len(new) == 1 and new[0] in turn.text
        assert w.order(new[0])["payment_history"] == [{"payment_id": "card_river", "amount": 162}]


@pytest.mark.asyncio
async def test_card_feedback_changes_the_booking(rw, demo_on):
    async with DemoWorld() as w:
        turn = await w.say("帮我订后天从纽约到西雅图的经济舱")
        turn = await w.say("换成商务舱，加上保险")
        args = turn.confirm["args"]
        assert args["cabin"] == "business" and args["insurance"] == "yes"
        assert args["payment_methods"][0]["amount"] == 332 + 18
        before = w.reservations(RIVER)
        turn = await w.say("取消", confirm=False, operation_id=turn.confirm["operation_id"])
        assert "没有预订" in turn.text and w.reservations(RIVER) == before


@pytest.mark.asyncio
async def test_latest_route_wins_over_an_earlier_choice(rw, demo_on):
    async with DemoWorld() as w:
        await w.say("后天从纽约飞西雅图有哪些航班")
        await w.say("就订这个")
        turn = await w.say("改成从旧金山到西雅图，经济舱")
        assert turn.confirm["args"]["flights"] == [{"flight_number": "WD111", "date": "2026-04-17"}]


@pytest.mark.asyncio
async def test_backend_refuses_the_showcase_refund(rw, demo_on, monkeypatch):
    setup.add_showcase_order(RIVER)
    async with DemoWorld() as w:
        turn = await w.say("帮我退掉订单 WD003A")
        assert "退票原因" in turn.text
        turn = await w.say("行程有变")
        assert turn.confirm["args"] == {"reservation_id": "WD003A", "reason": "change_of_plan"}
        turn = await w.approve(turn)
        assert "被后端拒绝" in turn.text and "超过 24 小时" in turn.text
        assert w.order("WD003A")["status"] == "active"

        # 同样的理由，24 小时内下单的订单可以退。
        turn = await w.approve(await w.say("帮我退掉订单 WD001A，行程有变", "s2"), "s2")
        assert "已取消" in turn.text and w.order("WD001A")["status"] == "cancelled"

        turn = await w.say("帮我查一下我名下都有哪些订单", "s3")
        assert "WD001A" in turn.text and "WD003A" in turn.text


@pytest.mark.asyncio
async def test_other_passengers_order_is_not_visible(rw, demo_on):
    async with DemoWorld() as w:
        turn = await w.say("帮我退掉订单 WD002A，行程有变")
        assert "名下没有订单 WD002A" in turn.text and turn.confirm is None


@pytest.mark.asyncio
@pytest.mark.parametrize("question, source", [
    ("基础经济舱的票可以退吗？", "可以退票的条件"),
    ("金卡会员坐经济舱能免费托运几件行李？", "免费托运行李额度"),
    ("我的航班延误了，可以申请补偿吗？", "补偿资格"),
    ("我想了解机票退改签和航班延误补偿的规则", "更改航班"),
])
async def test_policy_answers_quote_the_policy(rw, demo_on, question, source):
    async with DemoWorld() as w:
        turn = await w.say(question)
        assert turn.route[-1] == "policy_agent" and "出处" in turn.text and source in turn.text


@pytest.mark.asyncio
async def test_handoff_and_unsupported_requests(rw, demo_on):
    async with DemoWorld() as w:
        turn = await w.say("转人工")
        assert turn.route[-1] == "human_handoff" and "没有真实客服" in turn.text
        assert "演示模式" in (await w.say("给我讲个笑话", "s2")).text


@pytest.mark.parametrize("text, active, target", [
    ("你好", "booking_agent", "flight_search_agent"),
    ("因为身体不舒服", "cancel_refund_agent", "cancel_refund_agent"),
    ("订单 WD003A", "cancel_refund_agent", "cancel_refund_agent"),
    ("金卡能免费托运几件行李", "booking_agent", "policy_agent"),
    ("就订这个", "flight_search_agent", "booking_agent"),
    ("订单 WD001A 是哪天的", "", "reservation_agent"),
    ("可以帮我退票吗", "", "cancel_refund_agent"),
    ("从波士顿到西雅图明天有没有航班", "booking_agent", "flight_search_agent"),
])
def test_routing(text, active, target):
    prompt = [SystemMessage(content=""), HumanMessage(content=f"当前处理中的 Agent：{active or '无'}\n\n最近的对话：\n"
                                                      f"用户：{text}\n\n请决定由哪个 Agent 处理用户的最新消息。")]
    for schema in (RouteDecision, BusinessRouteDecision):
        assert DemoChatModel().with_structured_output(schema).invoke(prompt).target == target


@pytest.mark.parametrize("text, expected", [
    ("后天", "2026-04-17"), ("大后天", "2026-04-18"), ("5 天后", "2026-04-20"), ("4月20日", "2026-04-20"),
    ("1 月 3 日", "2027-01-03"), ("周五", "2026-04-17"), ("下周一", "2026-04-20"), ("周一", "2026-04-20"),
    ("2026-05-01", "2026-05-01"), ("2 月 30 日", None), ("随便", None),
])
def test_dates(text, expected):
    assert intent.travel_date(text, TODAY) == expected


def test_airports_follow_the_direction_of_travel():
    assert intent.airports("从纽约 JFK 飞西雅图") == ["JFK", "SEA"]
    assert intent.airports("去西雅图，从纽约出发") == ["JFK", "SEA"]
    assert intent.airports("garden") == []


@pytest.mark.asyncio
async def test_domestic_selection_and_booking(rw, demo_on):
    async with DemoWorld() as w:
        turn = await w.say("明天北京到上海有哪些直飞航班？")
        assert "北京时间" in turn.text and "WD201" in turn.text and "WD209" in turn.text
        turn = await w.say("帮我订第二班经济舱")
        args = turn.confirm["args"]
        assert (args["origin"], args["destination"]) == ("PKX", "PVG")
        assert args["flights"] == [{"flight_number": "WD209", "date": "2026-04-17"}]
        assert "08:25" in turn.confirm["summary_zh"]
        assert "预订成功" in (await w.approve(turn)).text
        turn = await w.say("查询明天 WD201", "s2")
        assert "WD201" in turn.text and "WD203" not in turn.text
        turn = await w.say("帮我订 2026-04-20 从 PEK 到 SHA 的 WD203 商务舱", "s3")
        assert turn.confirm["args"]["cabin"] == "business"
        assert turn.confirm["args"]["flights"][0]["flight_number"] == "WD203"


@pytest.mark.asyncio
async def test_domestic_policy_workflow(rw, demo_on):
    async with DemoWorld() as w:
        turn = await w.say("我想问行李可以带几件？")
        assert "随身行李，还是托运行李" in turn.text
        turn = await w.say("托运的，普通会员订票，经济舱。")
        assert "免费托运行李额度" in turn.text and "1 件" in turn.text
        for q, section in [("国内航班中转时间有什么限制？", "60 至 360 分钟"),
                           ("删除会话会取消订单吗？", "已完成的订单"),
                           ("能开电子发票吗？", "不签发正式电子发票")]:
            turn = await w.say(q)
            assert turn.route[-1] == "policy_agent" and not turn.confirm
            assert section in turn.text and "出处" in turn.text
