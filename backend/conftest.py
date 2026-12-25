"""pytest 共享配置。

环境约束（Apple Silicon / conda `kandongbaodan`）：
    faiss（经 milvus-lite 引入）与 torch / paddlepaddle 各自链接了一份
    `libomp.dylib`。两者在同一进程内先后初始化 OpenMP 运行时会触发
    `OMP: Error #15: ... libomp.dylib already initialized` 并直接 abort。

    这是平台相关的重复 OpenMP 运行时冲突，与代码逻辑无关。标准 workaround
    是设置 `KMP_DUPLICATE_LIB_OK=TRUE`，让进程继续（本项目在 macOS arm64
    实测稳定）。必须在任何可能加载 faiss / torch / paddle 的导入之前设置，
    因此放在 conftest 顶部最优先执行。
"""

import os

import pytest

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# Phase 10A：默认测试不跑「真实后台 ingestion」，也不强制 /ask 的 ready 门禁。
# 原因：ingestion 会写真实 data/parsed 并触发 embedding，既慢又会污染正式
# data 目录（现有 no_pollution 断言）。生产由部署环境变量显式开启（默认 true）。
# 两个开关均有专门测试用 monkeypatch 单独验证其开启时的行为。
os.environ.setdefault("AUTO_INGEST_ON_UPLOAD", "false")
os.environ.setdefault("REQUIRE_READY_FOR_ASK", "false")
os.environ.setdefault("ANALYSIS_PAYMENT_REQUIRED", "false")
os.environ.setdefault("MEMBERSHIP_REQUIRED", "false")


@pytest.fixture(autouse=True)
def _isolated_disk_capacity(monkeypatch):
    """Functional tests must not depend on the developer machine's disk usage.

    Resource guard tests override this with warning/critical capacities.
    """
    from types import SimpleNamespace
    from app.config import settings
    from app.services import disk_monitor
    gib = 1024 ** 3
    monkeypatch.setattr(disk_monitor.shutil, 'disk_usage',
                        lambda _: SimpleNamespace(total=100*gib, used=20*gib, free=80*gib))
    # TestClient startup must never deliver real operational emails.
    monkeypatch.setattr(settings, 'disk_alert_email_to', '')


@pytest.fixture(autouse=True)
def _legacy_api_test_identity(request: pytest.FixtureRequest, tmp_path):
    """Keep pre-auth API unit tests focused on their original behavior.

    This override exists only in pytest. New authentication tests use the real
    dependencies and explicitly verify that anonymous/cross-user access fails.
    """
    legacy_api_modules = {
        "test_api_retrieval", "test_chunking", "test_claim_verification",
        "test_deepseek_answer", "test_frontend_api", "test_ocr", "test_parse",
        "test_policies", "test_policy_summary", "test_reranker",
    }
    if request.module.__name__.split(".")[-1] not in legacy_api_modules:
        yield
        return

    from app.api.auth import get_auth_store, get_current_user, require_policy_owner
    from app.main import app
    from app.services.auth_store import AuthStore

    auth_store = AuthStore(tmp_path / "test_auth.sqlite3")
    _, user = auth_store.create_mock_session()
    app.dependency_overrides[get_auth_store] = lambda: auth_store
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_policy_owner] = lambda: user
    yield auth_store, user
    app.dependency_overrides.pop(get_auth_store, None)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(require_policy_owner, None)


@pytest.fixture(autouse=True)
def _isolated_request_quota_store(tmp_path, monkeypatch):
    """Each test represents an independent site; quotas must not leak between tests."""
    import sys
    from app.services.rate_limits import QuotaStore
    main = sys.modules.get('app.main')
    if main is None:
        return
    store = QuotaStore(tmp_path / 'request_limits.sqlite3')
    monkeypatch.setattr(main, '_request_quotas', lambda path: store)
