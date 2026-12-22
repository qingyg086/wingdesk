"""常见政策问法对应的条款小节。演示模式不调用大模型，用这张表决定引用哪些原文。"""

import re

_TOPICS = [
    (r"退改签", ("core/06_cancellation.md", "可以退票的条件"), ("core/05_modify.md", "更改航班")),
    (r"退款.*(到账|多久|几个|时间|工作日)|(多久|几天).*退款", ("core/06_cancellation.md", "退款方式与到账时间")),
    (r"(可以|能|条件|规则|情况|规定).*退(?!款)|退票.*(吗|规则|条件|规定)|取消订单.*条件",
     ("core/06_cancellation.md", "可以退票的条件"), ("core/06_cancellation.md", "只能整单取消")),
    (r"(?<!退)改签|(更改|改换|修改)(航班|机票)", ("core/05_modify.md", "更改航班"), ("core/05_modify.md", "更改舱位")),
    (r"补偿|赔偿|代金券.*延误|延误.*代金券", ("core/07_compensation.md", "补偿资格"),
     ("core/07_compensation.md", "航班延误"), ("core/07_compensation.md", "航班被取消")),
    (r"免费.*(行李|托运)|托运.*(几件|额度|多少)|行李额",
     ("core/03_checked_baggage.md", "免费托运行李额度"), ("core/03_checked_baggage.md", "超额行李费用")),
    (r"随身|手提|登机箱", ("extended/01_carry_on.md", "随身行李件数"), ("extended/01_carry_on.md", "尺寸与重量")),
    (r"保险", ("core/04_travel_insurance.md", "价格与保障"), ("core/04_travel_insurance.md", "购买时机")),
    (r"几个人|几位|人数", ("core/02_booking.md", "旅客与行程")),
    (r"支付|付款", ("core/02_booking.md", "支付规则")),
    (r"充电宝|锂电", ("extended/04_restricted_items.md", "锂电池与充电宝")),
]
MAX_SOURCES = 3


def sections_for(query: str) -> list[tuple[str, str]]:
    """命中的小节，先取每个主题的第一节，再补其余，最多三节。"""
    hits = [sections for pattern, *sections in _TOPICS if re.search(pattern, query)]
    ordered = [s[i] for i in range(MAX_SOURCES) for s in hits if i < len(s)]
    return list(dict.fromkeys(ordered))[:MAX_SOURCES]
