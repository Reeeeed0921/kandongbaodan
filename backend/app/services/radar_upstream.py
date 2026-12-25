"""Public-web discovery -> durable inbox -> unpublished Radar events.

No user/policy data is used for queries. Inbox failures can be resumed without
repeating successful fetches. Existing events are never overwritten or published.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from app.config import Settings
from app.llm.radar_discovery import DeepSeekArticleClassifier
from app.llm.radar_deepseek import DeepSeekRadarGenerator
from app.schemas.radar import RadarEventInput, RadarEventSourceInput
from app.services.radar_processor import RadarProcessor
from app.services.radar_store import RadarConflictError, RadarStore
from app.services.radar_web import DeepSeekWeb, RequestBudget, UpstreamError, public_url


QUERIES = {
    "claim_dispute": "保险 理赔 争议",
    "regulation": "保险 监管 处罚 site:nfra.gov.cn",
    "company_notice": "保险公司 公告 理赔 续保",
    "court_case": "保险 理赔 判决 site:court.gov.cn",
    "consumer_complaint": "保险 消费者 投诉",
    "media_report": "保险 理赔 新闻",
}


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


class DiscoveryInbox:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS radar_discovery_inbox (
                id TEXT PRIMARY KEY, url TEXT NOT NULL UNIQUE,
                search_json TEXT NOT NULL, query TEXT NOT NULL,
                title TEXT, content TEXT, decision_json TEXT,
                status TEXT NOT NULL DEFAULT 'pending', error_code TEXT,
                event_id TEXT, first_seen_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def discover(self, hit: dict, query: str) -> str:
        if not isinstance(hit, dict):
            raise UpstreamError("invalid_search_hit")
        url = public_url(hit.get("url"))
        identity = hashlib.sha256(url.encode()).hexdigest()
        # Save only provenance fields, not model-written search summaries.
        metadata = {key: hit.get(key) for key in ("title", "date", "site_name")}
        for key, value in metadata.items():
            if value is not None and (not isinstance(value, str) or len(value) > 2000):
                raise UpstreamError("invalid_search_metadata")
        with self.connect() as db:
            db.execute("""INSERT INTO radar_discovery_inbox
                (id,url,search_json,query,first_seen_at,updated_at) VALUES (?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                  search_json=CASE WHEN radar_discovery_inbox.event_id IS NULL
                    THEN excluded.search_json ELSE radar_discovery_inbox.search_json END,
                  query=excluded.query
            """, (identity, url, json.dumps(metadata, ensure_ascii=False), query, stamp(), stamp()))
        return identity

    def rows(self, limit: int, *, analyze: bool) -> list[dict]:
        with self.connect() as db:
            # Round-robin retry via updated_at prevents one bad source starving others.
            return [dict(row) for row in db.execute("""SELECT * FROM radar_discovery_inbox
                WHERE status NOT IN ('complete','rejected','conflict')
                  AND (? OR status != 'imported')
                ORDER BY updated_at,id LIMIT ?""", (int(analyze), limit))]

    def update(self, identity: str, **values) -> None:
        allowed = {"title", "content", "decision_json", "status", "error_code", "event_id"}
        if not values.keys() <= allowed:
            raise ValueError("Unsupported inbox field")
        values["updated_at"] = stamp()
        with self.connect() as db:
            db.execute(
                "UPDATE radar_discovery_inbox SET " + ",".join(f"{key}=?" for key in values) + " WHERE id=?",
                (*values.values(), identity),
            )


class RadarUpstream:
    def __init__(self, config: Settings, store: RadarStore, inbox: DiscoveryInbox,
                 web: DeepSeekWeb, classifier: DeepSeekArticleClassifier,
                 budget: RequestBudget):
        self.config, self.store, self.inbox = config, store, inbox
        self.web, self.classifier, self.budget = web, classifier, budget
        self._generator = None
        self._processor = None

    def _analyze(self, event_id: str) -> str:
        event = self.store.get_event(event_id)
        if event is None:
            raise UpstreamError("event_unavailable")
        if event.processing_status == "completed":
            return "skipped"
        if self._processor is None:
            self._generator = DeepSeekRadarGenerator(max_retries=0, timeout_s=self.config.radar_upstream_timeout_s)
            self._processor = RadarProcessor(self.store, self._generator)
        self.budget.take("llm")
        result = self._processor.process_event(event_id)
        if result.status == "failed":
            raise UpstreamError("analysis_" + (result.error_code or "failed"))
        if result.event.processing_status != "completed":
            raise UpstreamError("analysis_pending")
        return result.status

    def close(self) -> None:
        if self._generator is not None:
            self._generator._client.close()

    def _process(self, row: dict, analyze: bool) -> str:
        identity = row["id"]
        external_id = "deepseek-web:" + identity
        existing = self.store.get_event_by_external_id(external_id)
        if existing is not None:
            self.inbox.update(identity, event_id=existing.event_id, status="imported", error_code=None)
            if analyze:
                self._analyze(existing.event_id)
            self.inbox.update(identity, status="complete" if analyze else "imported", error_code=None)
            return "existing"

        metadata = json.loads(row["search_json"])
        if row["content"] is None:
            page = self.web.fetch(row["url"])
            content = page["content"].strip()
            if not 100 <= len(content) <= self.config.radar_upstream_max_content_chars:
                # Never silently truncate and represent a partial article as full text.
                raise UpstreamError("content_length_out_of_range")
            title = (page.get("title") or metadata.get("title") or "").strip()
            if not title or len(title) > 1000:
                raise UpstreamError("invalid_article_title")
            self.inbox.update(identity, title=title, content=content, error_code=None)
            row.update(title=title, content=content)

        try:
            raw_date = metadata.get("date")
            if not isinstance(raw_date, str):
                raise ValueError()
            published = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            if published.tzinfo is None or published.utcoffset() is None:
                raise ValueError()
            if published > datetime.now(timezone.utc) + timedelta(minutes=5):
                raise ValueError()
        except ValueError:
            # Search dates remain provider metadata requiring human source review.
            # Missing dates must not be replaced by crawl time or an LLM guess.
            raise UpstreamError("publication_date_needs_review") from None

        if row["decision_json"]:
            from app.llm.radar_discovery import ArticleDecision
            decision = ArticleDecision.model_validate_json(row["decision_json"])
        else:
            decision = self.classifier.classify(row["title"], row["content"])
            self.inbox.update(identity, decision_json=decision.model_dump_json())
        if not decision.relevant:
            self.inbox.update(identity, status="rejected", error_code=None)
            return "rejected"

        event = RadarEventInput(
            external_id=external_id, title=row["title"], content=row["content"],
            event_type=decision.event_type, published_at=published, is_test_data=False,
            sources=[RadarEventSourceInput(
                name=metadata.get("site_name") or urlsplit(row["url"]).hostname,
                url=row["url"], source_type="web", published_at=published,
                verification_status="unverified", is_primary=True,
            )],
        )
        try:
            saved, created = self.store.import_event(event)
        except RadarConflictError:
            self.inbox.update(identity, status="conflict", error_code="event_conflict")
            return "conflict"
        self.inbox.update(identity, event_id=saved.event_id, status="imported", error_code=None)
        if analyze:
            self._analyze(saved.event_id)
        self.inbox.update(identity, status="complete" if analyze else "imported", error_code=None)
        return "imported" if created else "existing"

    def run(self, queries: list[str], *, count: int, max_articles: int, analyze: bool) -> dict:
        report = {"queries": [], "articles": [], "requests": self.budget.used}
        for index, query in enumerate(queries):
            try:
                hits = self.web.search(query, count)
                accepted = invalid = 0
                for hit in hits:
                    try:
                        self.inbox.discover(hit, query)
                        accepted += 1
                    except UpstreamError:
                        invalid += 1
                report["queries"].append({"index": index, "accepted": accepted, "invalid": invalid})
            except UpstreamError as exc:
                report["queries"].append({"index": index, "error": exc.code})
                if exc.code.endswith(("http_401", "http_402")):
                    return report
        for row in self.inbox.rows(max_articles, analyze=analyze):
            try:
                result = self._process(row, analyze)
                report["articles"].append({"id": row["id"], "status": result})
            except UpstreamError as exc:
                self.inbox.update(row["id"], error_code=exc.code)
                report["articles"].append({"id": row["id"], "error": exc.code})
                if exc.code.endswith(("budget_exhausted", "http_401", "http_402")):
                    break
            except Exception:
                self.inbox.update(row["id"], error_code="processing_failed")
                report["articles"].append({"id": row["id"], "error": "processing_failed"})
        return report
