"""Phase 9.6 — SiliconFlow Cloud Reranker 单元测试。

默认全部 mock，绝不调用真实 SiliconFlow API。
真实 smoke 需要显式 gate：KDBD_SILICONFLOW_RERANKER_SMOKE=1。

安全：测试中不出现任何真实 API Key；用到的都是占位字符串。
"""

from __future__ import annotations

import os

import pytest
import requests

from app.reranking.siliconflow import SiliconFlowReranker
from app.schemas.retrieval import RetrievalResult

DUMMY_KEY = "test-dummy-key-not-real"


# ---------------- fake HTTP ----------------


class _FakeResp:
    def __init__(self, status_code: int, payload=None, raise_json: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._raise_json = raise_json

    def json(self):
        if self._raise_json:
            raise ValueError("invalid json body")
        return self._payload


class _FakeSession:
    """记录调用参数、按配置返回响应或抛异常。"""

    def __init__(self, resp=None, exc=None):
        self.resp = resp
        self.exc = exc
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"url": url, "headers": headers, "json": json, "timeout": timeout}
        )
        if self.exc is not None:
            raise self.exc
        return self.resp


def _candidates(n: int = 3) -> list:
    return [
        RetrievalResult(
            chunk_id=f"p-c{i:05d}",
            policy_id="p",
            text=f"候选文本{i}",
            page_start=i,
            page_end=i,
            score=0.9 - 0.1 * i,
            rank=i + 1,
            source_file="original.pdf",
        )
        for i in range(n)
    ]


def _payload(pairs):
    """pairs: [(index, score), ...]"""
    return {"results": [{"index": i, "relevance_score": s} for i, s in pairs]}


@pytest.fixture
def env_key(monkeypatch):
    monkeypatch.setenv("SILICONFLOW_API_KEY", DUMMY_KEY)


# ---------------- 成功路径 ----------------


def test_rerank_success_maps_all_fields(env_key):
    session = _FakeSession(resp=_FakeResp(200, _payload([(2, 0.95), (0, 0.7), (1, 0.1)])))
    r = SiliconFlowReranker(session=session)
    out = r.rerank("查询", _candidates(3), top_k=3)

    assert len(out) == 3
    # 按 relevance_score 降序：index2 -> index0 -> index1
    assert [o.chunk_id for o in out] == ["p-c00002", "p-c00000", "p-c00001"]
    assert [o.rerank_rank for o in out] == [1, 2, 3]
    assert [o.reranker_score for o in out] == [0.95, 0.7, 0.1]

    first = out[0]
    assert first.policy_id == "p"
    assert first.text == "候选文本2"
    assert first.page_start == 2 and first.page_end == 2
    assert first.source_file == "original.pdf"
    # 保留重排前信号
    assert first.retrieval_rank == 3
    assert abs(first.retrieval_score - 0.7) < 1e-9

    # 不 fallback
    assert r.reranker_fallback is False
    assert r.last_http_status == 200


def test_request_body_shape(env_key):
    session = _FakeSession(resp=_FakeResp(200, _payload([(0, 0.5)])))
    r = SiliconFlowReranker(session=session)
    r.rerank("查询", _candidates(2))

    call = session.calls[0]
    assert call["url"] == "https://api.siliconflow.cn/v1/rerank"
    assert call["headers"]["Authorization"] == f"Bearer {DUMMY_KEY}"
    body = call["json"]
    assert body["model"] == "BAAI/bge-reranker-v2-m3"
    assert body["query"] == "查询"
    assert body["documents"] == ["候选文本0", "候选文本1"]
    assert body["top_n"] == 2
    assert body["return_documents"] is False


def test_top_k_truncates(env_key):
    session = _FakeSession(
        resp=_FakeResp(200, _payload([(0, 0.9), (1, 0.8), (2, 0.7)]))
    )
    r = SiliconFlowReranker(session=session)
    assert len(r.rerank("q", _candidates(3), top_k=2)) == 2


def test_empty_candidates_no_request(env_key):
    session = _FakeSession(resp=_FakeResp(200, _payload([])))
    r = SiliconFlowReranker(session=session)
    assert r.rerank("q", []) == []
    assert session.calls == []


# ---------------- 失败 → RRF fallback（不回落本地模型） ----------------


@pytest.mark.parametrize(
    "session,expect_kind",
    [
        (_FakeSession(exc=requests.exceptions.ConnectTimeout("ct")), "connect_timeout"),
        (_FakeSession(exc=requests.exceptions.ReadTimeout("rt")), "read_timeout"),
        (_FakeSession(exc=requests.exceptions.ConnectionError("ce")), "network_error"),
        (_FakeSession(resp=_FakeResp(401, {})), "auth_error"),
        (_FakeSession(resp=_FakeResp(403, {})), "auth_error"),
        (_FakeSession(resp=_FakeResp(429, {})), "rate_limited"),
        (_FakeSession(resp=_FakeResp(500, {})), "server_error"),
        (_FakeSession(resp=_FakeResp(503, {})), "server_error"),
        (_FakeSession(resp=_FakeResp(400, {})), "http_error"),
        (_FakeSession(resp=_FakeResp(200, None, raise_json=True)), "malformed_json"),
        (_FakeSession(resp=_FakeResp(200, {"results": "notalist"})), "malformed_json"),
        (_FakeSession(resp=_FakeResp(200, {"results": [{"index": 9, "relevance_score": 0.5}]})), "invalid_index"),
        (_FakeSession(resp=_FakeResp(200, {"results": [{"index": "x", "relevance_score": 0.5}]})), "invalid_index"),
        (
            _FakeSession(
                resp=_FakeResp(
                    200,
                    {
                        "results": [
                            {"index": 0, "relevance_score": 0.5},
                            {"index": 0, "relevance_score": 0.4},
                        ]
                    },
                )
            ),
            "duplicate_index",
        ),
        (
            _FakeSession(resp=_FakeResp(200, {"results": [{"index": 0, "relevance_score": "bad"}]})),
            "malformed_json",
        ),
    ],
)
def test_failures_fallback_to_rrf(env_key, session, expect_kind):
    """任何失败都走 RRF 原始排名 TopK，不回落本地模型。"""
    r = SiliconFlowReranker(session=session)
    cands = _candidates(3)
    out = r.rerank("q", cands, top_k=2)

    assert r.reranker_fallback is True
    assert r.fallback_count == 1
    assert expect_kind in (r.last_error or "")

    # fallback 必须保持 Hybrid RRF 原始排名顺序（rank 1,2,...）
    assert [o.chunk_id for o in out] == ["p-c00000", "p-c00001"]
    assert [o.rerank_rank for o in out] == [1, 2]
    # rerank_rank 与 retrieval_rank 在 fallback 下一致
    assert [o.retrieval_rank for o in out] == [1, 2]


def test_missing_api_key_fallback(monkeypatch):
    monkeypatch.delenv("SILICONFLOW_API_KEY", raising=False)
    session = _FakeSession(resp=_FakeResp(200, _payload([(0, 0.9)])))
    r = SiliconFlowReranker(session=session)
    out = r.rerank("q", _candidates(3), top_k=3)

    assert r.reranker_fallback is True
    assert "missing_api_key" in (r.last_error or "")
    # key 缺失时不发请求
    assert session.calls == []
    assert len(out) == 3


def test_fallback_does_not_load_local_model(env_key, monkeypatch):
    """fallback 路径不得 import/加载 FlagEmbedding 本地权重。"""
    from app.reranking.local_bge import LocalBGEReranker

    def unexpected_load(_self):
        pytest.fail("云端重排失败不应加载本地 Cross-Encoder")

    monkeypatch.setattr(LocalBGEReranker, "_load", unexpected_load)

    session = _FakeSession(exc=requests.exceptions.ConnectionError("boom"))
    r = SiliconFlowReranker(session=session)
    r.rerank("q", _candidates(3))

    # 关键断言：fallback 结果不是本地模型产物，而是 RRF 顺序
    assert r.reranker_fallback is True
    assert [item.chunk_id for item in r.rerank("q", _candidates(2))] == [
        "p-c00000", "p-c00001"
    ]


def test_name_property(env_key):
    r = SiliconFlowReranker(session=_FakeSession(resp=_FakeResp(200, _payload([]))))
    assert "siliconflow" in r.name
    assert "bge-reranker-v2-m3" in r.name


def test_factory_builds_siliconflow(monkeypatch):
    monkeypatch.setenv("SILICONFLOW_API_KEY", DUMMY_KEY)
    from app.reranking.factory import build_reranker

    r = build_reranker("siliconflow", session=_FakeSession(resp=_FakeResp(200, _payload([]))))
    assert isinstance(r, SiliconFlowReranker)


# ---------------- 真实 smoke（gated） ----------------

SMOKE = os.getenv("KDBD_SILICONFLOW_RERANKER_SMOKE") == "1"


@pytest.mark.skipif(not SMOKE, reason="set KDBD_SILICONFLOW_RERANKER_SMOKE=1 to run")
def test_siliconflow_real_smoke():
    """真实 SiliconFlow 调用：确认 API 成功 / rank 顺序 / metadata 映射 / latency / 无 key 泄漏。"""
    assert os.getenv("SILICONFLOW_API_KEY"), "真实 smoke 需要 SILICONFLOW_API_KEY 环境变量"

    r = SiliconFlowReranker()  # 真实 session
    cands = _candidates(3)
    # 让第 3 条与 query 明显更相关，验证云端能把它排到 rank1
    cands[2].text = "本合同的犹豫期为20日，自您签收本主险合同次日起计算。"
    out = r.rerank("犹豫期是多少天？", cands, top_k=3)

    assert r.reranker_fallback is False, f"云端调用失败：{r.last_error}"
    assert r.last_http_status == 200
    assert r.last_latency_s is not None and r.last_latency_s > 0

    assert len(out) == 3
    assert [o.rerank_rank for o in out] == [1, 2, 3]
    # metadata 映射完整
    top = out[0]
    assert top.chunk_id.startswith("p-c")
    assert top.policy_id == "p"
    assert top.page_start >= 0
    assert top.source_file == "original.pdf"
    assert isinstance(top.reranker_score, float)

    # 云端应把最相关的（含犹豫期文本）排到 rank1
    assert top.chunk_id == "p-c00002", f"云端 rank1 不符预期：{top.chunk_id}"

    # 无 key 泄漏：响应/异常/结果中不得出现 key 值
    key = os.environ["SILICONFLOW_API_KEY"]
    blob = "".join(o.text for o in out) + str(r.last_error or "")
    assert key not in blob
