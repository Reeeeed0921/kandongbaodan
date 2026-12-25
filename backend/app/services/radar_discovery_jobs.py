"""User-scoped, bounded web discovery. Never publishes or rewrites Radar events."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import time
from typing import Literal
from urllib.parse import urlsplit
import uuid

from pydantic import BaseModel, ConfigDict, StrictBool
from app.config import Settings
from app.llm.radar_discovery import DeepSeekArticleClassifier
from app.services.radar_upstream import QUERIES
from app.services.radar_web import DeepSeekWeb, RequestBudget, UpstreamError, public_url

Category = Literal['regulation', 'claim_dispute', 'company_notice', 'court_case', 'consumer_complaint', 'media_report']


class DiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    category: Category = 'regulation'
    lookback_days: Literal[7, 30, 90] = 90
    force_refresh: StrictBool = False


class DiscoveryBusy(Exception):
    pass


_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='radar-web')


class RadarDiscoveryJobs:
    def __init__(self, path: Path, config: Settings, *, submit=None, web_factory=DeepSeekWeb,
                 classifier_factory=DeepSeekArticleClassifier, clock=time.time, on_completed=None):
        self.path, self.config = Path(path), config
        self.submit = submit or _POOL.submit
        self.web_factory, self.classifier_factory = web_factory, classifier_factory
        self.clock = clock
        self.on_completed = on_completed
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS radar_web_jobs (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, category TEXT NOT NULL,
                days INTEGER NOT NULL, created REAL NOT NULL, touched REAL NOT NULL,
                status TEXT NOT NULL, payload TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS idx_radar_web_user ON radar_web_jobs(user_id,created)')
            db.execute('''CREATE TABLE IF NOT EXISTS radar_web_favorites (
                user_id TEXT NOT NULL, url TEXT NOT NULL, payload TEXT NOT NULL,
                saved REAL NOT NULL, PRIMARY KEY(user_id,url))''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _recover(self, db, quota=None):
        # Interrupted workers cannot leave the UI permanently loading after restart.
        for row in db.execute("SELECT * FROM radar_web_jobs WHERE touched<?", (self.clock()-300,)).fetchall():
            payload = json.loads(row['payload'])
            if row['status'] != 'running':
                if payload.get('policy_matching_status') == 'processing':
                    payload.update(policy_matching_status='failed',stage='finished',message='资讯已保存，上次保单比对已中断，可重新比对')
                    db.execute('UPDATE radar_web_jobs SET payload=?,touched=? WHERE id=?',
                               (json.dumps(payload,ensure_ascii=False),self.clock(),row['id']))
                continue
            payload.update(status='failed', stage='finished', message='上次搜索已中断，请重新搜索')
            if quota:
                quota.release(row['id'])
            db.execute("UPDATE radar_web_jobs SET status='failed',payload=?,touched=? WHERE id=?",
                       (json.dumps(payload, ensure_ascii=False), self.clock(), row['id']))

    def latest(self, user_id: str, request: DiscoveryRequest, *, quota=None):
        with self.db() as db:
            self._recover(db, quota)
            row = db.execute('SELECT * FROM radar_web_jobs WHERE user_id=? AND category=? AND days=? ORDER BY created DESC LIMIT 1',
                             (user_id, request.category, request.lookback_days)).fetchone()
        return json.loads(row['payload']) if row else None

    def get(self, user_id: str, job_id: str, *, quota=None):
        with self.db() as db:
            self._recover(db, quota)
            row = db.execute('SELECT payload FROM radar_web_jobs WHERE user_id=? AND id=?', (user_id, job_id)).fetchone()
        return json.loads(row['payload']) if row else None

    def favorites(self, user_id: str):
        with self.db() as db:
            rows = db.execute('SELECT payload FROM radar_web_favorites WHERE user_id=? ORDER BY saved DESC', (user_id,)).fetchall()
        return [json.loads(row['payload']) for row in rows]

    def set_favorite(self, user_id: str, job_id: str, url: str, saved: bool):
        with self.db() as db:
            if not saved:
                db.execute('DELETE FROM radar_web_favorites WHERE user_id=? AND url=?', (user_id, url))
                return
            row = db.execute('SELECT payload FROM radar_web_jobs WHERE id=? AND user_id=?', (job_id, user_id)).fetchone()
            payload = json.loads(row['payload']) if row else {}
            article = next((item for item in payload.get('items', []) if item.get('url') == url), None)
            if article is None:
                raise LookupError('资讯不存在')
            db.execute('INSERT OR REPLACE INTO radar_web_favorites VALUES (?,?,?,?)',
                       (user_id, url, json.dumps(article, ensure_ascii=False), self.clock()))

    def start(self, user_id: str, request: DiscoveryRequest, *, quota=None, skip_cooldown=False):
        now = self.clock()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._recover(db, quota)
            pending = db.execute("SELECT * FROM radar_web_jobs WHERE user_id=? AND status='running' ORDER BY created DESC LIMIT 1", (user_id,)).fetchone()
            if pending:
                return json.loads(pending['payload'])
            recent = db.execute('SELECT * FROM radar_web_jobs WHERE user_id=? AND category=? AND days=? ORDER BY created DESC LIMIT 1',
                                (user_id, request.category, request.lookback_days)).fetchone()
            if not request.force_refresh and recent and recent['status'] in ('completed', 'partial_failed') and recent['created'] > now-900:
                result = json.loads(recent['payload'])
                result['cached'] = True
                return result
            if not skip_cooldown and db.execute('SELECT 1 FROM radar_web_jobs WHERE user_id=? AND created>? LIMIT 1', (user_id, now-30)).fetchone():
                raise DiscoveryBusy('请稍后再搜索')
            if db.execute("SELECT COUNT(*) FROM radar_web_jobs WHERE status='running'").fetchone()[0] >= 2:
                raise DiscoveryBusy('搜索服务繁忙，请稍后重试')
            job_id = str(uuid.uuid4())
            if quota:
                quota.reserve(user_id, job_id)
            payload = dict(id=job_id, category=request.category, lookback_days=request.lookback_days,
                           status='running', stage='searching', message='正在搜索公开保险信息',
                           created_at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
                           items=[], checked_count=0, found_count=0, errors=[], cached=False,
                           source_status='unverified', requests_used={})
            try:
                db.execute('INSERT INTO radar_web_jobs VALUES (?,?,?,?,?,?,?,?)',
                           (job_id, user_id, request.category, request.lookback_days, now, now, 'running', json.dumps(payload, ensure_ascii=False)))
            except Exception:
                if quota:
                    quota.release(job_id)
                raise
            db.execute("DELETE FROM radar_web_jobs WHERE created<? AND status!='running'", (now-7*86400,))
        try:
            self.submit(lambda: self._run(job_id, quota=quota))
        except Exception:
            payload.update(status='failed', stage='finished', message='搜索未能启动，请稍后重试')
            if quota:
                quota.release(job_id)
            self._save(payload)
        return payload

    def _save(self, payload):
        with self.db() as db:
            db.execute('UPDATE radar_web_jobs SET touched=?,status=?,payload=? WHERE id=?',
                       (self.clock(), payload['status'], json.dumps(payload, ensure_ascii=False), payload['id']))

    def _run(self, job_id, *, quota=None):
        with self.db() as db:
            row = db.execute('SELECT payload,user_id FROM radar_web_jobs WHERE id=?', (job_id,)).fetchone()
        payload = json.loads(row[0])
        budget = RequestBudget({'search': 1, 'fetch': 3, 'llm': 3})
        web = classifier = None
        try:
            web = self.web_factory(self.config, budget)
            classifier = self.classifier_factory(self.config, budget)
            since = datetime.now(timezone.utc)-timedelta(days=payload['lookback_days'])
            hits = web.search(f"{QUERIES[payload['category']]} after:{since.date().isoformat()}", 8)
            payload['found_count'] = len(hits)
            seen = set()
            for hit in hits:
                if payload['checked_count'] >= 3:
                    break
                try:
                    url = public_url(hit.get('url'))
                    # Simplified/traditional and alternate menu URLs of one NFRA article are one item.
                    doc = re.search(r'(?:[?&])docId=([^&]+)', url)
                    identity = ('nfra:'+doc[1]) if doc and urlsplit(url).hostname in {'www.nfra.gov.cn', 'big5.nfra.gov.cn', 'nfra.gov.cn'} else url
                    if identity in seen:
                        continue
                    seen.add(identity)
                    payload['checked_count'] += 1
                    payload.update(stage='reading', message=f"正在读取第{payload['checked_count']}篇来源正文")
                    self._save(payload)
                    page = web.fetch(url)
                    content = page['content'].strip()
                    if not 100 <= len(content) <= self.config.radar_upstream_max_content_chars:
                        raise UpstreamError('content_length_out_of_range')
                    title = page.get('title') or hit.get('title') or urlsplit(url).hostname
                    if not isinstance(title, str) or len(title) > 1000:
                        raise UpstreamError('invalid_article_title')
                    raw_date = hit.get('date')
                    search_date = None
                    if isinstance(raw_date, str):
                        try:
                            stamp = datetime.fromisoformat(raw_date.replace('Z', '+00:00'))
                            if stamp.tzinfo and stamp < datetime.now(timezone.utc)+timedelta(days=1):
                                search_date = stamp.date().isoformat()
                        except ValueError:
                            pass
                    match = re.search(r'(?:发布时间|发布日期|發佈時間|發佈日期)[：:\s]+(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})', content)
                    original_date = None
                    if match:
                        try:
                            original_date = datetime(*map(int, match.groups())).date().isoformat()
                        except ValueError:
                            pass
                    actual_date = original_date or search_date
                    if actual_date and actual_date < since.date().isoformat():
                        continue
                    item = dict(title=title, url=url, site_name=urlsplit(url).hostname,
                                published_on=actual_date, date_basis='原文标注' if original_date else ('搜索标注，需核对' if search_date else '日期未提供'),
                                content=content, evidence_quote='', event_type=None, analysis_status='unavailable')
                    payload.update(stage='analyzing', message='正在识别事件类型并核对原文依据')
                    self._save(payload)
                    try:
                        decision = classifier.classify(title, content)
                        if not decision.relevant:
                            continue
                        item.update(evidence_quote=decision.evidence_quote, event_type=decision.event_type,
                                    analysis_status='completed')
                        if getattr(decision, 'analysis', None) is not None:
                            item['analysis'] = decision.analysis.model_dump(mode='json')
                    except UpstreamError as error:
                        payload['errors'].append(error.code)
                    payload['items'].append(item)
                    self._save(payload)
                except UpstreamError as error:
                    payload['errors'].append(error.code)
                    if error.code.endswith(('http_401', 'http_402', 'budget_exhausted')):
                        break
            payload.update(status='partial_failed' if payload['errors'] else 'completed', stage='finished',
                           message='已完成联网发现' if payload['items'] else '本次未找到可展示的相关资讯，不代表没有风险')
        except UpstreamError as error:
            payload.update(status='failed', stage='finished', errors=[error.code], message='联网服务暂不可用，请稍后重试')
        except Exception:
            payload.update(status='failed', stage='finished', errors=['discovery_failed'], message='联网服务暂不可用，请稍后重试')
        finally:
            for client in (web, classifier):
                if client is not None:
                    try:
                        client.close()
                    except Exception:
                        pass
            payload['requests_used'] = budget.used
            if quota:
                if payload['status'] == 'failed' or (payload['errors'] and not payload['items']):
                    quota.release(job_id)
                else:
                    quota.finish(job_id)
            self._save(payload)
            if self.on_completed and payload['status'] in {'completed', 'partial_failed'}:
                payload.update(policy_matching_status='processing', stage='matching', message='资讯已保存，正在比对保单条款')
                self._save(payload)
                try:
                    payload['policy_matching'] = self.on_completed(row['user_id'])
                    payload['policy_matching_status'] = 'completed'
                    payload.update(stage='finished', message='已完成联网发现与保单条款比对')
                except Exception:
                    payload.update(policy_matching_status='failed', stage='finished', message='资讯已保存，保单比对暂未完成，可稍后重试')
                self._save(payload)
