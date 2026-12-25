"""Phase 8A — Evidence Builder 测试。

覆盖 spec 第 14 条 A-O：
A. Top3 -> E1/E2/E3
B. 顺序按 rerank rank
C. metadata / page 保留
D. 相同 chunk_id 去重
E. 相同归一化文本去重
F. overlap 不造成明显重复 context
G. character budget 生效
H. truncated 标记正确
I. 多页 citation 正确
J. wrong policy -> error
K. 空结果 -> 空 pack
L. deterministic
M. 输入对象不被 mutation
N. render 不含 reranker/retrieval 分数
O. render 含 evidence id / page / chunk id

默认 pytest 不依赖任何模型。
"""

from app.evidence import (
    EvidenceBuilder,
    build_evidence_pack,
    render_evidence_context,
)
from app.schemas.evidence import EvidenceItem, EvidencePack, AnswerCitation, GroundedAnswer
from app.schemas.retrieval import RerankedResult


def _mk(
    chunk_id: str,
    rerank_rank: int,
    *,
    policy_id: str = "pingan_1810",
    text: str = "合同内容",
    page_start: int = 1,
    page_end: int = 1,
    source_file: str = "pingan_1810.pdf",
    retrieval_rank: int = 1,
    retrieval_score: float = 0.5,
    reranker_score: float = 1.0,
) -> RerankedResult:
    return RerankedResult(
        chunk_id=chunk_id,
        policy_id=policy_id,
        text=text,
        page_start=page_start,
        page_end=page_end,
        source_file=source_file,
        retrieval_score=retrieval_score,
        retrieval_rank=retrieval_rank,
        reranker_score=reranker_score,
        rerank_rank=rerank_rank,
    )


# A. Top3 -> E1/E2/E3
def test_top3_yields_e1_e2_e3():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1),
        _mk("pingan_1810-c00002", rerank_rank=2, text="第二条内容"),
        _mk("pingan_1810-c00003", rerank_rank=3, text="第三条内容"),
    ]
    pack = build_evidence_pack("pingan_1810", "测试查询", results)
    assert pack.evidence_count == 3
    assert [e.evidence_id for e in pack.evidences] == ["E1", "E2", "E3"]


# B. 顺序按 rerank rank（乱序输入）
def test_order_follows_rerank_rank():
    results = [
        _mk("pingan_1810-c00009", rerank_rank=3, text="rank3"),
        _mk("pingan_1810-c00001", rerank_rank=1, text="rank1"),
        _mk("pingan_1810-c00005", rerank_rank=2, text="rank2"),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    assert [e.chunk_id for e in pack.evidences] == [
        "pingan_1810-c00001",
        "pingan_1810-c00005",
        "pingan_1810-c00009",
    ]
    assert [e.rerank_rank for e in pack.evidences] == [1, 2, 3]


# C. metadata / page 保留
def test_metadata_and_page_preserved():
    results = [
        _mk(
            "pingan_1810-c00042",
            rerank_rank=1,
            text="宽限期条款",
            page_start=6,
            page_end=6,
            source_file="pingan_1810.pdf",
        )
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    ev = pack.evidences[0]
    assert ev.chunk_id == "pingan_1810-c00042"
    assert ev.policy_id == "pingan_1810"
    assert ev.source_file == "pingan_1810.pdf"
    assert ev.page_start == 6 and ev.page_end == 6
    assert ev.text == "宽限期条款"
    assert ev.retrieval_rank == 1 and ev.rerank_rank == 1


# D. 相同 chunk_id 去重
def test_duplicate_chunk_id_removed():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, text="A 条款"),
        _mk("pingan_1810-c00001", rerank_rank=2, text="A 条款 重复"),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    assert pack.evidence_count == 1
    assert pack.evidences[0].chunk_id == "pingan_1810-c00001"


# E. 相同归一化文本去重（不同 chunk_id）
def test_identical_normalized_text_removed():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, text="宽限期 为 六十 日。"),
        _mk("pingan_1810-c00002", rerank_rank=2, text="宽限期为六十日。"),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    assert pack.evidence_count == 1


# F. overlap 不造成明显重复 context
def test_overlap_trim_removes_duplicate_boundary():
    shared = (
        "保险合同约定宽限期为六十日，宽限期内我们仍承担保险责任，"
        "宽限期后未交费则合同效力中止，详见条款第八条之规定。"
    )
    assert len(shared) >= 40  # 超过默认 overlap 阈值
    head = "本保险合同自成立之日起生效。"
    tail = "投保人未按期交纳保险费的法律后果见第九条。"
    chunk_a = head + shared          # shared 在尾部
    chunk_b = shared + tail          # shared 在头部
    results = [
        _mk("pingan_1810-c00010", rerank_rank=1, text=chunk_a, page_start=5, page_end=5),
        _mk("pingan_1810-c00011", rerank_rank=2, text=chunk_b, page_start=6, page_end=6),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results, overlap_trim_threshold=40)
    ev1, ev2 = pack.evidences
    # 第二条证据开头不应再包含完整的 shared 重复区域
    assert not ev2.text.startswith(shared)
    # 渲染后的上下文里，shared 只应出现一次（来自 E1）
    rendered = render_evidence_context(pack)
    assert rendered.count(shared) == 1


# G. character budget 生效（限制条数）
def test_character_budget_limits_items():
    results = [
        _mk(f"pingan_1810-c0000{i}", rerank_rank=i, text="x" * 50)
        for i in range(1, 8)
    ]
    pack = build_evidence_pack(
        "pingan_1810", "q", results, max_context_characters=120
    )
    # 每条 50 字符：120 // 50 = 2 条，第三条 50 > 剩余 20 会被截断
    assert pack.evidence_count <= 3
    assert pack.context_character_count <= 120


# H. truncated 标记正确
def test_single_evidence_truncated_flag():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, text="a" * 300, page_start=3, page_end=3),
        _mk("pingan_1810-c00002", rerank_rank=2, text="b" * 300),
    ]
    pack = build_evidence_pack(
        "pingan_1810", "q", results, max_context_characters=100
    )
    assert pack.truncated_count == 1
    assert pack.evidences[0].truncated is True
    assert pack.evidences[0].character_count == 100


# I. 多页 citation 正确
def test_multi_page_and_single_page_label():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, text="单页", page_start=6, page_end=6),
        _mk("pingan_1810-c00002", rerank_rank=2, text="跨页", page_start=5, page_end=6),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    e1, e2 = pack.evidences
    assert e1.page_label() == "page 6"
    assert e2.page_label() == "pages 5-6"
    rendered = render_evidence_context(pack)
    assert "Source: page 6" in rendered
    assert "Source: pages 5-6" in rendered


# J. wrong policy -> error
def test_wrong_policy_fails_fast():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, policy_id="other_policy"),
    ]
    import pytest

    with pytest.raises(ValueError):
        build_evidence_pack("pingan_1810", "q", results)


# K. 空结果 -> 空 pack
def test_empty_results_yields_empty_pack():
    pack = build_evidence_pack("pingan_1810", "q", [])
    assert pack.evidence_count == 0
    assert pack.evidences == []
    assert pack.context_character_count == 0
    assert render_evidence_context(pack) == ""


# L. deterministic
def test_deterministic_build():
    results = [
        _mk("pingan_1810-c00003", rerank_rank=2, text="B 条款"),
        _mk("pingan_1810-c00001", rerank_rank=1, text="A 条款"),
        _mk("pingan_1810-c00002", rerank_rank=3, text="C 条款"),
    ]
    p1 = build_evidence_pack("pingan_1810", "q", results)
    p2 = build_evidence_pack("pingan_1810", "q", results)
    assert [e.evidence_id for e in p1.evidences] == [e.evidence_id for e in p2.evidences]
    assert [e.chunk_id for e in p1.evidences] == [e.chunk_id for e in p2.evidences]
    assert p1.model_dump() == p2.model_dump()


# M. 输入对象不被 mutation
def test_input_not_mutated():
    r = _mk("pingan_1810-c00001", rerank_rank=1, text="原始文本")
    original_text = r.text
    build_evidence_pack("pingan_1810", "q", [r])
    assert r.text == original_text


# N. render 不含 reranker/retrieval 分数
def test_render_context_excludes_scores():
    results = [
        _mk(
            "pingan_1810-c00001",
            rerank_rank=1,
            text="现金价值条款内容",
            retrieval_score=0.8732,
            reranker_score=2.95,
        )
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    rendered = render_evidence_context(pack)
    assert "0.8732" not in rendered
    assert "2.95" not in rendered
    assert "score" not in rendered.lower()
    assert "rerank" not in rendered.lower()


# O. render 含 evidence id / page / chunk id
def test_render_context_contains_ids_and_pages():
    results = [
        _mk("pingan_1810-c00009", rerank_rank=1, text="宽限期", page_start=6, page_end=6),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    rendered = render_evidence_context(pack)
    assert "[Evidence E1]" in rendered
    assert "Chunk: pingan_1810-c00009" in rendered
    assert "Source: page 6" in rendered


# 质量守卫：空文本 / 非法页码被过滤
def test_quality_guard_filters_empty_and_bad_pages():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, text="   "),          # 空文本
        _mk("pingan_1810-c00002", rerank_rank=2, text="有效", page_start=0, page_end=0),  # 非法页码
        _mk("pingan_1810-c00003", rerank_rank=3, text="有效条款", page_start=2, page_end=3),
    ]
    pack = build_evidence_pack("pingan_1810", "q", results)
    assert pack.evidence_count == 1
    assert pack.evidences[0].chunk_id == "pingan_1810-c00003"


# evidence_count 与 evidences 自动同步
def test_evidence_pack_count_syncs():
    pack = EvidencePack(
        policy_id="pingan_1810",
        query="q",
        evidence_count=99,  # 故意写错，应被 post_init 修正
        evidences=[EvidenceItem(evidence_id="E1", chunk_id="x", policy_id="pingan_1810", page_start=1, page_end=1, text="t", retrieval_rank=1, rerank_rank=1)],
    )
    assert pack.evidence_count == 1


# 长文本 + budget 组合：不从中途随意截断导致 provenance 错误
def test_provenance_preserved_under_budget():
    results = [
        _mk("pingan_1810-c00001", rerank_rank=1, text="a" * 40, page_start=1, page_end=1),
        _mk("pingan_1810-c00002", rerank_rank=2, text="b" * 40, page_start=2, page_end=2),
    ]
    pack = build_evidence_pack(
        "pingan_1810", "q", results, max_context_characters=60
    )
    # 第一条完整，第二条被截断，但页码等 provenance 字段不受影响
    assert pack.evidences[0].page_start == 1
    if pack.evidence_count == 2:
        assert pack.evidences[1].page_start == 2
        assert pack.evidences[1].truncated is True


# Phase 8B 占位 schema 可构造（不实现生成）
def test_phase8b_answer_contract_schema():
    cit = AnswerCitation(evidence_id="E1", page_start=6, page_end=6)
    ans = GroundedAnswer(answer="", citations=[cit], insufficient_evidence=False)
    assert ans.citations[0].evidence_id == "E1"
    # 默认不应凭空给出答案
    assert ans.answer == ""
