// AIRPORT_CITY / ENUMS 由 data/airline/airports_zh.json、enums_zh.json 生成，改动请两边同步。

export const AIRPORT_CITY: Record<string, string> = {
  "JFK": "纽约",
  "SEA": "西雅图",
  "DEN": "丹佛",
  "PDX": "波特兰",
  "BOS": "波士顿",
  "SFO": "旧金山",
  "PEK": "北京首都",
  "PKX": "北京大兴",
  "SHA": "上海虹桥",
  "PVG": "上海浦东",
  "CAN": "广州白云",
  "SZX": "深圳宝安",
  "CTU": "成都双流",
  "TFU": "成都天府",
  "CKG": "重庆江北",
  "HGH": "杭州萧山",
  "NKG": "南京禄口",
  "XIY": "西安咸阳",
  "WUH": "武汉天河",
  "CSX": "长沙黄花",
  "CGO": "郑州新郑",
  "XMN": "厦门高崎",
  "FOC": "福州长乐",
  "TAO": "青岛胶东",
  "TNA": "济南遥墙",
  "TSN": "天津滨海",
  "DLC": "大连周水子",
  "SHE": "沈阳桃仙",
  "HRB": "哈尔滨太平",
  "CGQ": "长春龙嘉",
  "KMG": "昆明长水",
  "LJG": "丽江三义",
  "KWE": "贵阳龙洞堡",
  "NNG": "南宁吴圩",
  "KWL": "桂林两江",
  "HAK": "海口美兰",
  "SYX": "三亚凤凰",
  "URC": "乌鲁木齐天山",
  "LHW": "兰州中川",
  "LXA": "拉萨贡嘎",
  "HET": "呼和浩特白塔",
  "TYN": "太原武宿",
  "NGB": "宁波栎社",
  "KHN": "南昌昌北",
  "HFE": "合肥新桥"
}

export const ENUMS: Record<string, Record<string, string>> = {
  "cabin": {
    "basic_economy": "基础经济舱",
    "economy": "经济舱",
    "business": "商务舱"
  },
  "flight_type": {
    "one_way": "单程",
    "round_trip": "往返"
  },
  "membership": {
    "regular": "普通会员",
    "silver": "银卡会员",
    "gold": "金卡会员"
  },
  "flight_status": {
    "available": "可预订",
    "on time": "准点",
    "delayed": "延误",
    "flying": "飞行中",
    "landed": "已降落",
    "cancelled": "已取消"
  },
  "payment_source": {
    "credit_card": "信用卡",
    "gift_card": "礼品卡",
    "certificate": "旅行代金券"
  },
  "card_brand": {
    "visa": "Visa",
    "mastercard": "万事达卡"
  },
  "insurance": {
    "yes": "已购买",
    "no": "未购买"
  },
  "reservation_status": {
    "active": "有效",
    "cancelled": "已取消"
  }
}

// 工具名 → 中文动作
export const TOOL_LABELS: Record<string, string> = {
  get_user_details: '查询会员资料',
  get_reservation_details: '查询订单',
  list_all_airports: '查询机场列表',
  search_direct_flight: '搜索直飞航班',
  search_onestop_flight: '搜索中转航班',
  book_reservation: '预订机票',
  update_reservation_flights: '修改航班 / 舱位',
  update_reservation_passengers: '修改乘客信息',
  update_reservation_baggages: '修改托运行李',
  cancel_reservation: '取消订单',
  send_certificate: '发放代金券',
  calculate: '计算金额',
  think: '梳理思路',
  transfer_to_human_agents: '转接人工客服',
  query_flight_routes: '查询航线图谱',
  query_vector_db: '检索政策文档',
}

export function airport(code: unknown): string {
  const c = String(code ?? '')
  const city = AIRPORT_CITY[c]
  return city ? `${city} ${c}` : c
}

export function enumZh(category: string, value: unknown): string {
  const v = String(value ?? '')
  return ENUMS[category]?.[v] ?? v
}

// 把一次工具调用翻译成一行中文，例如"搜索直飞航班 · 纽约 JFK → 西雅图 SEA · 2026-04-20"
export function describeTool(name: string, args: Record<string, unknown> = {}): string {
  const parts = [TOOL_LABELS[name] ?? name]
  if (args.origin && args.destination) parts.push(`${airport(args.origin)} → ${airport(args.destination)}`)
  if (args.date) parts.push(String(args.date))
  if (args.reservation_id) parts.push(`订单 ${args.reservation_id}`)
  if (args.cabin) parts.push(enumZh('cabin', args.cabin))
  if (name === 'send_certificate' && args.amount != null) parts.push(`$${args.amount}`)
  if (name === 'calculate' && args.expression) parts.push(String(args.expression))
  if (name === 'query_vector_db' && args.query) parts.push(`“${args.query}”`)
  return parts.join(' · ')
}
