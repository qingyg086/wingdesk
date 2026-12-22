"""演示模式的政策检索：在内存里对同一份政策语料做 BM25，不需要 Milvus 和向量模型。
常见问法直接对应到条款小节（见 topics.py），其余问题按 BM25 排序。
中文按相邻两字切分，英文和数字按词切分。效果不如正式的混合检索加重排，只用于演示。
"""

import math
import re
from collections import Counter
from functools import lru_cache

from core.policy_retrieval import corpus
from demo.topics import sections_for

K1, B = 1.2, 0.75
TITLE_WEIGHT = 3
_WORD = re.compile(r"[a-z0-9]+")
_HAN = re.compile(r"[\u4e00-\u9fff]+")


def tokens(text: str) -> list[str]:
    text = text.lower()
    grams = [run[i:i + 2] for run in _HAN.findall(text) for i in range(max(1, len(run) - 1))]
    return grams + _WORD.findall(text)


class MemoryRetriever:
    """接口与 PolicyRetriever.search 相同。"""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.docs = [Counter(tokens(r["text"]) + tokens(f"{r['title']} {r['section']}") * TITLE_WEIGHT) for r in rows]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.average = sum(self.lengths) / len(self.lengths)
        df = Counter(t for d in self.docs for t in d)
        self.idf = {t: math.log(1 + (len(rows) - n + 0.5) / (n + 0.5)) for t, n in df.items()}

    def search(self, query: str, mode: str = "bm25", limit: int = 3) -> list[dict]:
        terms = set(tokens(query))
        preferred = sections_for(query)
        scored = []
        for row, doc, length in zip(self.rows, self.docs, self.lengths):
            norm = K1 * (1 - B + B * length / self.average)
            score = sum(self.idf[t] * doc[t] * (K1 + 1) / (doc[t] + norm) for t in terms if t in doc)
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda x: -x[0])
        # 常见问法先给出对应条款，其余按 BM25 排序补齐。
        first = [r for key in preferred for r in self.rows if (r["source"], r["section"]) == key]
        rest = [r for _, r in scored if r not in first]
        return (first + rest)[:limit]


@lru_cache(maxsize=1)
def get_memory_retriever() -> MemoryRetriever:
    return MemoryRetriever(corpus()[0])
