"""常见政策问法对应的条款小节。演示模式不调用大模型，用这张表决定引用哪些原文。"""

import re

_TOPICS = [
    (r"机场.*(选|区别|有几个)|三字码|同城|虹桥.*浦东|首都.*大兴|双流.*天府", ("extended/19_domestic_travel.md", "城市与机场")),
    (r"跨日|次日|时区|北京时间|哪天.*(日期|起飞)", ("extended/19_domestic_travel.md", "时区与跨日")),
    (r"候补|停售|当天.*(订|买)|提前.*(买票|订票)|售票", ("extended/19_domestic_travel.md", "售票窗口与候补")),
    (r"航站楼|机型", ("extended/19_domestic_travel.md", "航站楼与机型变更")),
    (r"直挂|中转.*行李|行李.*中转|重新托运", ("extended/20_connections.md", "中转行李直挂")),
    (r"错过.*(后续|下一|中转)|误联", ("extended/20_connections.md", "错过后续航班")),
    (r"换机场|改签.*机场", ("core/05_modify.md", "同城不同机场")),
    (r"跨机场|不同机场|机场间", ("extended/20_connections.md", "跨机场中转"), ("core/05_modify.md", "同城不同机场")),
    (r"(中转|转机|衔接).*(时间|多久|分钟|小时|预留|间隔)", ("extended/20_connections.md", "中转时间")),
    (r"发票|报销|行程单|凭证", ("extended/21_receipts.md", "订单凭证与发票")),
    (r"删除.*(聊天|会话|对话)|清空.*聊天", ("extended/21_receipts.md", "删除会话与取消订单")),
    (r"回执|断网|超时|重复扣|支付.*中断", ("extended/21_receipts.md", "支付后页面中断")),
    (r"(舱位|经济舱|商务舱).*(差别|区别|怎么选|不同)", ("extended/22_fares.md", "三种舱位怎么选")),
    (r"费用示例|总价.*算|订单金额", ("extended/22_fares.md", "订单金额示例")),
    (r"币种|美元结算|人民币|换汇", ("extended/22_fares.md", "币种与额外费用")),
    (r"锁座|锁价|余票|票价.*变化|保留座位", ("core/02_booking.md", "票价与余座")),
    (r"证件|身份证|户口簿|护照", ("extended/15_travel_documents.md", "有效证件"), ("extended/15_travel_documents.md", "姓名一致")),
    (r"姓名|名字|出生日期|改名|改乘客", ("core/05_modify.md", "更改乘客"), ("extended/15_travel_documents.md", "姓名一致")),
    (r"改签.*(差价|付款|支付)|退差价", ("core/05_modify.md", "变更差价与支付")),
    (r"只退|部分退|退一|退返程|24.*小时", ("core/06_cancellation.md", "退票时间与范围"), ("core/06_cancellation.md", "可以退票的条件")),
    (r"礼品卡|代金券.*退|退款明细", ("extended/13_payment_methods.md", "改签与退款时的支付"), ("extended/13_payment_methods.md", "使用限制")),
    (r"超重|超尺寸|超大行李|托运.*(大小|尺寸|重量|重|公斤|千克|厘米)", ("core/03_checked_baggage.md", "普通托运行李尺寸与重量"), ("core/03_checked_baggage.md", "超重与超尺寸")),
    (r"行李.*(减少|减掉|增加|加购|买多)|加购.*行李", ("core/03_checked_baggage.md", "订票后修改行李")),
    (r"行李.*(破损|损坏|坏了)", ("extended/03_baggage_irregularity.md", "行李破损"), ("extended/03_baggage_irregularity.md", "线上客服可办理范围")),
    (r"行李.*(丢|延误|没到|找不到)|没.*领到.*行李", ("extended/03_baggage_irregularity.md", "行李延误"), ("extended/03_baggage_irregularity.md", "行李丢失"), ("extended/03_baggage_irregularity.md", "线上客服可办理范围")),
    (r"运动器材|自行车|滑雪板|高尔夫|冲浪板", ("extended/02_special_baggage.md", "运动器材")),
    (r"乐器|提琴", ("extended/02_special_baggage.md", "乐器")),
    (r"化妆品|液体|液态|喷雾", ("extended/04_restricted_items.md", "液体")),
    (r"宠物|带猫|带狗|猫咪|小狗|航空箱", ("extended/05_pets.md", "客舱宠物"), ("extended/05_pets.md", "托运宠物"), ("extended/05_pets.md", "线上客服可办理范围")),
    (r"服务犬|导盲犬", ("extended/05_pets.md", "服务犬")),
    (r"婴儿|宝宝|儿童票|孩子.*(票|占座)", ("extended/06_infants_children.md", "订票要求"), ("extended/06_infants_children.md", "年龄定义"), ("extended/06_infants_children.md", "行李")),
    (r"无人陪伴|孩子.*(独自|单独|一个人)|儿童.*(独自|单独|一个人)", ("extended/07_unaccompanied_minor.md", "适用范围"), ("extended/07_unaccompanied_minor.md", "服务限制"), ("extended/07_unaccompanied_minor.md", "线上客服可办理范围")),
    (r"轮椅", ("extended/08_special_assistance.md", "轮椅服务"), ("extended/08_special_assistance.md", "申请时间")),
    (r"值机|登机牌", ("extended/10_check_in_boarding.md", "在线值机"), ("extended/10_check_in_boarding.md", "机场柜台值机"), ("extended/10_check_in_boarding.md", "线上客服可办理范围")),
    (r"登机口|登机时间|开始登机", ("extended/10_check_in_boarding.md", "登机")),
    (r"误机|错过登机", ("extended/10_check_in_boarding.md", "误机")),
    (r"选座|靠窗|相邻座位|连座", ("extended/11_seats.md", "座位分配"), ("extended/11_seats.md", "线上客服可办理范围")),
    (r"特殊餐|儿童餐|素食|清真餐", ("extended/16_onboard_service.md", "特殊餐食")),
    (r"无人陪伴.*(费用|价格|钱|收费)", ("extended/07_unaccompanied_minor.md", "费用")),
    (r"行李架|登机口.*托运|手提.*超", ("extended/01_carry_on.md", "超出规定怎么办")),
    (r"行李.*超额|超额.*(行李|托运)|托运.*(收费|多少钱)", ("core/03_checked_baggage.md", "超额行李费用")),
    (r"会员.*升级|升级.*会员|怎么.*(银卡|金卡)", ("extended/12_membership.md", "升级条件")),
    (r"机上.*(餐|吃)|餐饮", ("extended/16_onboard_service.md", "餐饮")),
    (r"会员权益|金卡权益|银卡权益", ("extended/12_membership.md", "会员权益")),

    (r"退改签", ("core/06_cancellation.md", "可以退票的条件"), ("core/05_modify.md", "更改航班")),
    (r"退款.*(到账|多久|几个|时间|工作日)|(多久|几天).*退款", ("core/06_cancellation.md", "退款方式与到账时间")),
    (r"(可以|能|条件|规则|情况|规定).*退(?!款)|退票.*(吗|规则|条件|规定)|取消订单.*条件",
     ("core/06_cancellation.md", "可以退票的条件"), ("core/06_cancellation.md", "只能整单取消")),
    (r"(?<!退)改签|(更改|改换|修改)(航班|机票)", ("core/05_modify.md", "更改航班"), ("core/05_modify.md", "更改舱位")),
    (r"补偿|赔偿|代金券.*延误|延误.*代金券", ("core/07_compensation.md", "补偿资格"),
     ("core/07_compensation.md", "航班延误"), ("core/07_compensation.md", "航班被取消")),
    (r"托运的|免费.*(行李|托运)|托运.*(几件|额度|多少件)|行李额|托运行李$",
     ("core/03_checked_baggage.md", "免费托运行李额度"), ("core/03_checked_baggage.md", "超额行李费用")),
    (r"随身|手提|登机箱", ("extended/01_carry_on.md", "随身行李件数"), ("extended/01_carry_on.md", "尺寸与重量")),
    (r"保险", ("core/04_travel_insurance.md", "价格与保障"), ("core/04_travel_insurance.md", "购买时机")),
    (r"几个人|几位|人数", ("core/02_booking.md", "旅客与行程")),
    (r"支付|付款", ("core/02_booking.md", "支付规则")),
    (r"充电宝|锂电|3[Cc]标", ("extended/04_restricted_items.md", "锂电池与充电宝")),
]
MAX_SOURCES = 3


def sections_for(query: str) -> list[tuple[str, str]]:
    """命中的小节，先取每个主题的第一节，再补其余，最多三节。"""
    query = query.rsplit("补充：", 1)[-1]
    hits = [sections for pattern, *sections in _TOPICS if re.search(pattern, query)]
    if re.search(r"行李.*(延误|丢失|破损|损坏)", query) and "航班" not in query:
        hits = [h for h in hits if h[0][0] != "core/07_compensation.md"]
    ordered = [s[i] for i in range(MAX_SOURCES) for s in hits if i < len(s)]
    return list(dict.fromkeys(ordered))[:MAX_SOURCES]
