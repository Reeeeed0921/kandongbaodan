"""Deterministic character-based 文档分块器。

算法（纯确定性，无随机、无模型、无网络）：

    1. 按 page_number 升序遍历 ParsedDocument.pages。
    2. 跳过空白页（strip 后为空），不产生空 chunk。
    3. 逐页拼接成一条字符流，同时构造等长的 page_of_char 映射，
       记录每个字符属于哪一页；页间插入 PAGE_SEPARATOR 防止相邻页文本粘连，
       分隔符归属「前一页」。
    4. 以 chunk_size 为窗口、step = chunk_size - chunk_overlap 为步长滑动：
           chunk_i = combined[i*step : i*step + chunk_size]
       page_start = 首字符所属页，page_end = 末字符所属页（跨页时自然 > page_start）。
    5. 到达末尾即停；最后一块不足 chunk_size 时原样保留，不填充不丢弃。

性质：
    - 文本不丢失：任意相邻 chunk 的窗口覆盖连续区间，首块从头开始、末块到结尾。
    - 顺序不乱码：严格按页号与字符原始顺序，中文按字符切分（Python str 为 Unicode）。
    - 页码映射不被 overlap 破坏：页码来自字符映射，与窗口滑动无关。
    - 同输入同输出：无字典遍历、无集合、无随机，chunk_id 由 policy_id + 序号生成。
"""

from __future__ import annotations

from app.schemas.chunk import ChunkedDocument, DocumentChunk
from app.schemas.document import ParsedDocument

# 页与页之间插入的分隔符，避免上一页末字与下一页首字被粘连成一个词
PAGE_SEPARATOR = "\n"


def _validate_params(chunk_size: int, chunk_overlap: int) -> None:
    """校验分块参数，非法时抛出 ValueError（由 service 层转为 400/500）。"""
    if chunk_size < 1:
        raise ValueError(f"chunk_size 必须 >= 1，当前为 {chunk_size}")
    if chunk_overlap < 0:
        raise ValueError(f"chunk_overlap 不能为负数，当前为 {chunk_overlap}")
    if chunk_overlap >= chunk_size:
        raise ValueError(
            f"chunk_overlap({chunk_overlap}) 必须小于 chunk_size({chunk_size})，"
            "否则滑动窗口无法前进"
        )


def _build_char_stream(document: ParsedDocument) -> tuple[str, list[int]]:
    """把逐页文本拼成字符流，并返回每个字符对应的页码。

    空页（文本 strip 后为空）直接跳过，不进入字符流，
    因此不会生成空白 chunk。
    """
    parts: list[str] = []
    page_of_char: list[int] = []
    previous_page: int | None = None

    # 显式按页号排序，保证即使 pages 顺序异常也严格按文档顺序拼接
    for page in sorted(document.pages, key=lambda p: p.page_number):
        text = page.text
        if not text or not text.strip():
            continue

        if previous_page is not None:
            parts.append(PAGE_SEPARATOR)
            page_of_char.extend([previous_page] * len(PAGE_SEPARATOR))

        parts.append(text)
        page_of_char.extend([page.page_number] * len(text))
        previous_page = page.page_number

    return "".join(parts), page_of_char


def chunk_document(
    document: ParsedDocument,
    chunk_size: int,
    chunk_overlap: int,
) -> ChunkedDocument:
    """把 ParsedDocument 切分为一组带页码区间的 chunk。

    Args:
        document: 解析结果（来源可以是 native parser 或 OCR，本函数不关心）。
        chunk_size: 每个 chunk 的最大字符数。
        chunk_overlap: 相邻 chunk 之间的重叠字符数。

    Returns:
        ChunkedDocument，chunks 按文档顺序排列。

    Raises:
        ValueError: chunk_size / chunk_overlap 非法。
    """
    _validate_params(chunk_size, chunk_overlap)

    combined, page_of_char = _build_char_stream(document)
    total = len(combined)
    step = chunk_size - chunk_overlap

    chunks: list[DocumentChunk] = []
    if total > 0:
        start = 0
        index = 0
        while start < total:
            end = min(start + chunk_size, total)
            text = combined[start:end]
            chunks.append(
                DocumentChunk(
                    chunk_id=f"{document.policy_id}-c{index:05d}",
                    text=text,
                    character_count=len(text),
                    page_start=page_of_char[start],
                    page_end=page_of_char[end - 1],
                )
            )
            index += 1
            if end >= total:
                break
            start += step

    return ChunkedDocument(
        policy_id=document.policy_id,
        source_file=document.source_file,
        chunk_count=len(chunks),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        chunks=chunks,
    )
