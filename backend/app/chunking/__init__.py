"""文档分块（chunking）。

职责单一：ParsedDocument -> ChunkedDocument。

设计要点：
    1. 只依赖 ParsedDocument，不关心文本来自 native parser 还是 OCR。
    2. 按页号顺序拼接，全程维护「每个字符属于哪一页」的映射，
       因此 overlap 也不会破坏页码映射。
    3. 固定窗口滑动：步长 = chunk_size - chunk_overlap。
    4. chunk 跨页时记录 page_start / page_end。
    5. 空页直接跳过，不产生无意义的空 chunk。
    6. 完全确定性：相同输入多次运行结果逐字节一致。

不做：Embedding / Vector DB / Retrieval / 语义分块 / LLM。
"""

from __future__ import annotations
