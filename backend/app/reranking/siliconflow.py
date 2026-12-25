"""SiliconFlow 云端 Reranker（BAAI/bge-reranker-v2-m3）。

Endpoint: POST https://api.siliconflow.cn/v1/rerank
Model:    BAAI/bge-reranker-v2-m3

安全约束（与 DeepSeek provider 一致）：
- API Key 只通过 os.getenv("SILICONFLOW_API_KEY") 读取，
  绝不写进代码 / config / 日志 / 测试 / Git。
- 构造时不要求 Key（惰性）；真实调用时缺失/为空 → 视为失败，走 fallback。
- 绝不打印 API Key，也绝不把它写进任何异常消息/返回值。
- 绝不发送整份 PDF：只发送 query + 已召回的 candidate chunk 文本。

失败策略（Phase 9.6 item 7）：
- **不回落 LocalBGEReranker**（本地模型是当前生产延迟瓶颈）。
- 改为使用 Hybrid RRF 原始排名 → TopK，并在实例上记录
  `reranker_fallback=True` 与 `last_error`。

覆盖的错误（item 6）：
- connect timeout / read timeout / 其他网络异常
- 401 / 403（鉴权）
- 429（限流）
- 5xx（服务端）
- 4xx 其他
- malformed JSON（非 dict / results 缺失 / 项非 dict / score 非数值）
- invalid index（非整数 / 越界）
- duplicate index（重复）
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

import requests

from app.config import settings
from app.reranking.base import Reranker
from app.schemas.retrieval import RetrievalResult, RerankedResult


class SiliconFlowRerankError(Exception):
    """云端 rerank 调用失败（受控错误；不向上抛，由 rerank() 内部转 fallback）。"""

    def __init__(self, kind: str, detail: str = "") -> None:
        self.kind = kind
        self.detail = detail
        super().__init__(f"{kind}: {detail}")


class SiliconFlowReranker(Reranker):
    """云端 Cross-Encoder 重排器：SiliconFlow /v1/rerank（bge-reranker-v2-m3）。"""

    def __init__(
        self,
        model_name: Optional[str] = None,
        endpoint: Optional[str] = None,
        connect_timeout: Optional[float] = None,
        read_timeout: Optional[float] = None,
        session: Optional[Any] = None,
    ) -> None:
        self._model_name = model_name or settings.siliconflow_rerank_model
        self._endpoint = endpoint or settings.siliconflow_rerank_endpoint
        self._connect_timeout = (
            settings.siliconflow_connect_timeout_s
            if connect_timeout is None
            else connect_timeout
        )
        self._read_timeout = (
            settings.siliconflow_read_timeout_s if read_timeout is None else read_timeout
        )
        # session 可注入（测试用 fake，无需真实网络）
        self._session = session

        # 观测指标（供 benchmark / 日志使用）
        self.reranker_fallback = False
        self.last_error: Optional[str] = None
        self.last_http_status: Optional[int] = None
        self.last_latency_s: Optional[float] = None
        self.fallback_count = 0
        self.call_count = 0

    @property
    def name(self) -> str:
        return f"siliconflow:{self._model_name}"

    def _api_key(self) -> str | None:
        """只读环境变量，绝不缓存/落盘/打印。"""
        return os.getenv("SILICONFLOW_API_KEY")

    def rerank(
        self,
        query: str,
        candidates: List[RetrievalResult],
        top_k: Optional[int] = None,
    ) -> List[RerankedResult]:
        if not candidates:
            return []
        top_k = top_k or settings.reranker_final_k

        self.reranker_fallback = False
        self.last_error = None
        self.call_count += 1

        try:
            data = self._post(query, candidates)
            ranked = self._map_results(data, candidates)
        except SiliconFlowRerankError as exc:
            # item 7：不回落本地模型，改用 Hybrid RRF 原始排名。
            self.reranker_fallback = True
            self.fallback_count += 1
            self.last_error = f"{exc.kind}: {exc.detail}"
            return self._rrf_fallback(candidates, top_k)

        return ranked[:top_k]

    # ---------------- HTTP ----------------

    def _post(self, query: str, candidates: List[RetrievalResult]) -> Dict[str, Any]:
        api_key = self._api_key()
        if not api_key:
            raise SiliconFlowRerankError(
                "missing_api_key", "SILICONFLOW_API_KEY 未设置或为空"
            )

        documents = [c.text for c in candidates]
        body: Dict[str, Any] = {
            "model": self._model_name,
            "query": query,
            "documents": documents,
            "top_n": len(documents),
            "return_documents": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        http = self._session or requests
        t0 = time.perf_counter()
        try:
            resp = http.post(
                self._endpoint,
                headers=headers,
                json=body,
                timeout=(self._connect_timeout, self._read_timeout),
            )
        except requests.exceptions.ConnectTimeout as exc:
            raise SiliconFlowRerankError("connect_timeout", str(exc)) from exc
        except requests.exceptions.ReadTimeout as exc:
            raise SiliconFlowRerankError("read_timeout", str(exc)) from exc
        except requests.exceptions.Timeout as exc:
            raise SiliconFlowRerankError("timeout", str(exc)) from exc
        except requests.exceptions.RequestException as exc:
            raise SiliconFlowRerankError("network_error", str(exc)) from exc
        except Exception as exc:  # 非 requests 异常（含注入 fake session 抛错）
            raise SiliconFlowRerankError("network_error", str(exc)) from exc
        finally:
            self.last_latency_s = time.perf_counter() - t0

        status = getattr(resp, "status_code", None)
        self.last_http_status = status

        if status in (401, 403):
            raise SiliconFlowRerankError("auth_error", f"HTTP {status}")
        if status == 429:
            raise SiliconFlowRerankError("rate_limited", "HTTP 429")
        if status is not None and status >= 500:
            raise SiliconFlowRerankError("server_error", f"HTTP {status}")
        if status is not None and status != 200:
            raise SiliconFlowRerankError("http_error", f"HTTP {status}")

        try:
            data = resp.json()
        except Exception as exc:
            raise SiliconFlowRerankError("malformed_json", str(exc)) from exc

        return data

    # ---------------- 结果映射 ----------------

    def _map_results(
        self, data: Any, candidates: List[RetrievalResult]
    ) -> List[RerankedResult]:
        if not isinstance(data, dict):
            raise SiliconFlowRerankError("malformed_json", "响应根对象不是 dict")

        results = data.get("results")
        if not isinstance(results, list):
            raise SiliconFlowRerankError("malformed_json", "results 缺失或非 list")

        seen: set = set()
        scored: List[tuple] = []
        n = len(candidates)

        for item in results:
            if not isinstance(item, dict):
                raise SiliconFlowRerankError("malformed_json", "result 项不是 dict")

            idx = item.get("index")
            score = item.get("relevance_score")

            # invalid index：非整数 / 越界
            if isinstance(idx, bool) or not isinstance(idx, int):
                raise SiliconFlowRerankError("invalid_index", f"index={idx!r}")
            if idx < 0 or idx >= n:
                raise SiliconFlowRerankError(
                    "invalid_index", f"index={idx} 越界(合法 0..{n - 1})"
                )
            # duplicate index
            if idx in seen:
                raise SiliconFlowRerankError("duplicate_index", f"index={idx} 重复")
            seen.add(idx)

            # malformed score
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise SiliconFlowRerankError(
                    "malformed_json", f"relevance_score={score!r}"
                )

            scored.append((float(score), candidates[idx]))

        # 按 relevance_score 降序，重新编号 rank
        scored.sort(key=lambda x: x[0], reverse=True)

        out: List[RerankedResult] = []
        for rank, (score, c) in enumerate(scored, start=1):
            out.append(
                RerankedResult(
                    chunk_id=c.chunk_id,
                    policy_id=c.policy_id,
                    text=c.text,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    source_file=c.source_file,
                    retrieval_score=c.score,
                    retrieval_rank=c.rank,
                    reranker_score=score,
                    rerank_rank=rank,
                )
            )
        return out

    # ---------------- Fallback ----------------

    def _rrf_fallback(
        self, candidates: List[RetrievalResult], top_k: int
    ) -> List[RerankedResult]:
        """云 reranker 失败：直接用 Hybrid RRF 原始排名（不加载本地模型）。

        reranker_score 沿用检索分数（保持与「按分数降序」语义一致），
        rerank_rank 按 RRF 原始排名重新编号。
        """
        ordered = sorted(candidates, key=lambda c: c.rank)
        out: List[RerankedResult] = []
        for rank, c in enumerate(ordered[:top_k], start=1):
            out.append(
                RerankedResult(
                    chunk_id=c.chunk_id,
                    policy_id=c.policy_id,
                    text=c.text,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    source_file=c.source_file,
                    retrieval_score=c.score,
                    retrieval_rank=c.rank,
                    reranker_score=c.score,
                    rerank_rank=rank,
                )
            )
        return out
