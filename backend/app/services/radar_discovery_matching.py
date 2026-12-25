"""Owner-private discovery-to-contract checks. No network, embeddings, or generation."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import uuid

from app.config import settings
from app.evidence import EvidenceBuilder
from app.schemas.radar import RadarEventAnalysis, RadarEventType, RadarClauseType
from app.schemas.retrieval import RerankedResult
from app.services.document_chunker import DocumentChunkerService
from app.services.policy_storage import PolicyStorage
from app.services.policy_ingestion import read_status
from app.services.radar_matching import RadarMatchingService, _INSURANCE_ALIASES, _CLAUSE_ALIASES, _topic_hits, _specific_terms
from app.services.radar_processor import _validate_against_event
from app.services.radar_web import public_url, UpstreamError

MATCHER_VERSION = 'owner-local-clauses-v1'
MAX_SOURCES = 30


def source_key(url):
    normalized = public_url(url)
    parsed = urlsplit(normalized)
    doc = parse_qs(parsed.query).get('docId')
    if parsed.hostname in {'www.nfra.gov.cn','big5.nfra.gov.cn','nfra.gov.cn'} and doc:
        return 'nfra:' + doc[0]
    return normalized


def _public_analysis(source):
    """Old cached articles get conservative lexical extraction, never a new model call."""
    if not source['eligible']:
        return None
    kind = RadarEventType(source['event_type'])
    original = source['title'] + '。' + source['evidence_quote']
    context = SimpleNamespace(title=source['title'],content=source['content'],event_type=kind)
    if source.get('analysis') is not None:
        try:
            result = RadarEventAnalysis.model_validate(source['analysis'])
            _validate_against_event(context,result)
            if any(term not in original for term in [*result.disease_terms,*result.dispute_points,*result.keywords]):
                return None
            if any(not any(alias in original for alias in _CLAUSE_ALIASES[kind]) for kind in result.clause_types if kind != RadarClauseType.OTHER):
                return None
            return result
        except (ValueError,TypeError):
            return None
    types = [kind for kind,aliases in _INSURANCE_ALIASES.items() if any(alias in original for alias in aliases)]
    clauses = [kind for kind,aliases in _CLAUSE_ALIASES.items() if any(alias in original for alias in aliases)]
    diseases = [term for term in ('恶性肿瘤','白血病','脑中风','心肌梗死','糖尿病','肾功能衰竭','重大器官移植') if term in original]
    specific = [term for term in ('既往症','医保外用药','院外购药','质子重离子','人工关节','特定药品') if term in original]
    return RadarEventAnalysis(summary='公开资讯中的保险事件要素，来源尚未核实。',
        insurance_type=types[0] if len(types)==1 else None,companies=[],products=[],disease_terms=diseases,
        clause_types=clauses,dispute_points=specific,keywords=diseases+specific,consumer_impact=None,
        information_basis='unknown')


class DiscoveryPolicyMatcher:
    def __init__(self,path,auth_store,*,policy_storage=None,chunker=None,status_reader=None,clock=None):
        self.path=Path(path)
        self.auth_store=auth_store
        self.storage=policy_storage or PolicyStorage()
        self.chunker=chunker or DocumentChunkerService()
        self.status_reader=status_reader or read_status
        self.clock=clock or time.time

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(str(self.path) if write else self.path.resolve().as_uri()+'?mode=ro',
                           uri=not write,timeout=10)
        db.row_factory=sqlite3.Row
        try:
            if write:
                db.execute('''CREATE TABLE IF NOT EXISTS radar_discovery_policy_checks(
                  owner TEXT NOT NULL,policy_id TEXT NOT NULL,source_key TEXT NOT NULL,
                  source_fingerprint TEXT NOT NULL,policy_fingerprint TEXT NOT NULL,matcher_version TEXT NOT NULL,
                  status TEXT NOT NULL,reason TEXT NOT NULL,topics_json TEXT NOT NULL,clauses_json TEXT NOT NULL,
                  checked_at TEXT,token TEXT,started_at REAL NOT NULL,error_code TEXT,
                  PRIMARY KEY(owner,policy_id,source_key))''')
            with db:yield db
        finally:db.close()

    def sources(self,owner):
        result={}
        with self.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='radar_web_jobs'").fetchone():return {}
            rows=db.execute("SELECT payload FROM radar_web_jobs WHERE user_id=? AND status IN ('completed','partial_failed') ORDER BY created DESC,rowid DESC",(owner,)).fetchall()
        for row in rows:
            try:items=json.loads(row['payload']).get('items',[])
            except (ValueError,AttributeError):continue
            if not isinstance(items,list):continue
            for item in items:
                if not isinstance(item,dict):continue
                try:
                    key=source_key(item.get('url'))
                    if key in result:continue
                    title,content=item['title'],item['content']
                    if not isinstance(title,str) or not isinstance(content,str) or not 1<=len(title)<=1000 or not 100<=len(content)<=settings.radar_upstream_max_content_chars:continue
                    quote=item.get('evidence_quote','')
                    event_type=item.get('event_type')
                    eligible=(item.get('analysis_status')=='completed' and event_type in {v.value for v in RadarEventType}
                              and isinstance(quote,str) and 20<=len(quote)<=600 and quote in content)
                    published=item.get('published_on')
                    try:date.fromisoformat(published)
                    except (TypeError,ValueError):published=None
                    source=dict(source_id=hashlib.sha256((owner+'\0'+key).encode()).hexdigest(),key=key,
                        title=title,url=public_url(item['url']),site_name=urlsplit(item['url']).hostname or '',
                        published_on=published,date_basis=item.get('date_basis') or '日期未提供',event_type=event_type if eligible else None,
                        content=content,evidence_quote=quote,analysis=item.get('analysis'),eligible=eligible)
                    source['fingerprint']=hashlib.sha256(json.dumps(source,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                    result[key]=source
                except (KeyError,TypeError,ValueError,UpstreamError):continue
                if len(result)>=MAX_SOURCES:return result
        return result

    def snapshot(self,owner,policy_id):
        if not self.auth_store.owns_policy(policy_id,owner) or not self.storage.exists(policy_id):return None
        digest=hashlib.sha256()
        original=self.storage.policy_dir(policy_id)/'original.pdf'
        try:
            if self.status_reader(policy_id).get('status')!='ready':return None
            info=original.stat();digest.update(f'{info.st_size}:{info.st_mtime_ns}'.encode())
            directory=self.chunker.chunks_path(policy_id).parent
            for name in ('parsed.json','chunks.json'):
                p=directory/name;digest.update(name.encode());digest.update(p.read_bytes() if p.exists() else b'missing')
            chunked=self.chunker.load_chunked(policy_id)
            if chunked and (chunked.policy_id!=policy_id or chunked.chunk_count!=len(chunked.chunks)
                            or len({c.chunk_id for c in chunked.chunks})!=len(chunked.chunks)):
                chunked=None
        except Exception:return None
        return digest.hexdigest(),chunked

    def _claim(self,owner,policy_id,source,policy_fp):
        now=self.clock()
        with self.db(write=True) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM radar_discovery_policy_checks WHERE owner=? AND policy_id=? AND source_key=?',
                           (owner,policy_id,source['key'])).fetchone()
            same=row and (row['source_fingerprint'],row['policy_fingerprint'],row['matcher_version'])==(source['fingerprint'],policy_fp,MATCHER_VERSION)
            if same and (row['status'] in {'matched','not_matched','insufficient_evidence'} or
                         row['status']=='processing' and row['started_at']>now-300):return None
            token=uuid.uuid4().hex
            db.execute('''INSERT INTO radar_discovery_policy_checks VALUES (?,?,?,?,?,?,'processing','','[]','[]',NULL,?,?,NULL)
              ON CONFLICT(owner,policy_id,source_key) DO UPDATE SET source_fingerprint=excluded.source_fingerprint,
              policy_fingerprint=excluded.policy_fingerprint,matcher_version=excluded.matcher_version,status='processing',
              reason='',topics_json='[]',clauses_json='[]',checked_at=NULL,token=excluded.token,started_at=excluded.started_at,error_code=NULL''',
              (owner,policy_id,source['key'],source['fingerprint'],policy_fp,MATCHER_VERSION,token,now))
            return token

    def _compute(self,policy_id,source,chunked):
        analysis=_public_analysis(source)
        if analysis is None:return 'insufficient_evidence','资讯分类或原文依据尚未通过核对，暂不能判断关联。',[],[]
        if not chunked or not chunked.chunks:return 'failed','保单条款尚未准备完成，暂无法比对。',[],[]
        terms=list(dict.fromkeys([*analysis.disease_terms,*_specific_terms(analysis)]))
        ranked=sorted(enumerate(chunked.chunks),key=lambda pair:(-sum(term in pair[1].text for term in terms)*4-len(_topic_hits(pair[1].text,analysis)),pair[0]))[:12]
        hits=[RerankedResult(policy_id=policy_id,chunk_id=c.chunk_id,text=c.text,source_file=chunked.source_file,
              page_start=c.page_start,page_end=c.page_end,retrieval_score=0.0,retrieval_rank=n,
              reranker_score=0.0,rerank_rank=n) for n,(_,c) in enumerate(ranked,1)]
        pack=EvidenceBuilder(max_evidence_items=12,max_context_characters=24000).build(policy_id,'private_public_article_topics',hits)
        status,reason,ids,topics=RadarMatchingService._decide(analysis,pack,chunked.chunks[0].text,[c.text for c in chunked.chunks])
        manifest={c.chunk_id:c for c in chunked.chunks}
        clauses=[]
        if status=='matched':
            for item in pack.evidences:
                if item.chunk_id not in ids:continue
                original=manifest[item.chunk_id]
                if item.policy_id!=policy_id or item.source_file!=chunked.source_file or item.page_start!=original.page_start or item.page_end!=original.page_end or item.text not in original.text:
                    return 'failed','合同依据未通过来源校验。',[],[]
                clauses.append(dict(evidence_id=item.evidence_id,chunk_id=item.chunk_id,page_start=item.page_start,
                    page_end=item.page_end,section_title=None,excerpt=item.text,match_reason=reason,relevance_reason=None))
            if not clauses:return 'insufficient_evidence','缺少可验证的合同依据。',[],[]
        return status,reason,topics,clauses

    def compare(self,owner):
        sources=self.sources(owner)
        checked_policies=0
        for policy_id in sorted(self.auth_store.owned_policy_ids(owner)):
            snapshot=self.snapshot(owner,policy_id)
            if snapshot is None:continue
            checked_policies+=1
            policy_fp,chunked=snapshot
            for source in sources.values():
                token=self._claim(owner,policy_id,source,policy_fp)
                if token is None:continue
                try:status,reason,topics,clauses=self._compute(policy_id,source,chunked)
                except Exception:status,reason,topics,clauses='failed','本地条款比对未完成，请重试。',[],[]
                current=self.snapshot(owner,policy_id)
                fresh=self.sources(owner).get(source['key'])
                if current is None or current[0]!=policy_fp or fresh is None or fresh['fingerprint']!=source['fingerprint']:continue
                with self.db(write=True) as db:
                    db.execute('''UPDATE radar_discovery_policy_checks SET status=?,reason=?,topics_json=?,clauses_json=?,
                      checked_at=?,token=NULL,error_code=? WHERE owner=? AND policy_id=? AND source_key=? AND token=?
                      AND source_fingerprint=? AND policy_fingerprint=? AND matcher_version=?''',
                      (status,reason,json.dumps(topics,ensure_ascii=False),json.dumps(clauses,ensure_ascii=False),
                       datetime.fromtimestamp(self.clock(),timezone.utc).isoformat(),'local_check_failed' if status=='failed' else None,
                       owner,policy_id,source['key'],token,source['fingerprint'],policy_fp,MATCHER_VERSION))
        totals=dict(status='completed',checked_policy_count=checked_policies,source_count=len(sources),checked_count=0,matched_count=0,insufficient_count=0,failed_count=0)
        for policy_id in self.auth_store.owned_policy_ids(owner):
            check,_=self.policy_view(owner,policy_id)
            for key in ('checked_count','matched_count','insufficient_count','failed_count'):totals[key]+=check[key]
        return totals

    def policy_view(self,owner,policy_id):
        sources=self.sources(owner)
        summary=dict(status='not_compared',source_count=len(sources),checked_count=0,matched_count=0,
                     not_matched_count=0,insufficient_count=0,failed_count=0,last_checked_at=None,message=None)
        snapshot=self.snapshot(owner,policy_id)
        if snapshot is None:
            summary['message']='保单尚未分析完成，暂不能比对资讯。'
            return summary,[]
        with self.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='radar_discovery_policy_checks'").fetchone():rows=[]
            else:rows=db.execute('SELECT * FROM radar_discovery_policy_checks WHERE owner=? AND policy_id=?',(owner,policy_id)).fetchall()
        events=[];running=0
        for row in rows:
            source=sources.get(row['source_key'])
            if not source or (row['source_fingerprint'],row['policy_fingerprint'],row['matcher_version'])!=(source['fingerprint'],snapshot[0],MATCHER_VERSION):continue
            status=row['status']
            if status=='processing':running+=row['started_at']>self.clock()-300;continue
            clauses=[]
            topics=[]
            if status=='matched':
                try:
                    clauses=json.loads(row['clauses_json'])
                    topics=json.loads(row['topics_json'])
                    manifest={chunk.chunk_id:chunk for chunk in snapshot[1].chunks} if snapshot[1] else {}
                    if not isinstance(topics,list) or not all(isinstance(topic,str) for topic in topics) or not row['checked_at'] or not clauses or any(not isinstance(clause,dict) or clause.get('chunk_id') not in manifest or
                        clause.get('page_start')!=manifest[clause['chunk_id']].page_start or
                        clause.get('page_end')!=manifest[clause['chunk_id']].page_end or
                        not clause.get('excerpt') or clause['excerpt'] not in manifest[clause['chunk_id']].text for clause in clauses):
                        status='failed'
                except (ValueError,TypeError,KeyError):status='failed'
            if status=='failed':summary['failed_count']+=1
            else:
                summary['checked_count']+=1
                field={'matched':'matched_count','not_matched':'not_matched_count','insufficient_evidence':'insufficient_count'}.get(status)
                if field:summary[field]+=1
            if row['checked_at'] and (not summary['last_checked_at'] or row['checked_at']>summary['last_checked_at']):summary['last_checked_at']=row['checked_at']
            if status=='matched':
                try:
                    events.append({key:source[key] for key in ('source_id','title','url','site_name','published_on','date_basis','event_type','evidence_quote') } |
                      dict(policy_id=policy_id,source_status='unverified',match_reason=row['reason'],matched_topics=topics,clauses=clauses,checked_at=row['checked_at']))
                except (ValueError,TypeError,KeyError):continue
        if running:summary.update(status='processing',message='正在将已发现资讯与本保单条款比对。')
        elif summary['failed_count']:summary.update(status='partial_failed' if summary['checked_count'] else 'failed',message='部分条款比对尚未完成，请重试。')
        elif summary['matched_count']:summary.update(status='matched',message='已找到与本保单条款对应的资讯，来源尚未核实。')
        elif summary['checked_count']:summary.update(status='no_evidence',message=f"已比对{summary['checked_count']}条资讯，暂未找到足够的合同依据。")
        else:summary['message']='暂无已发现资讯可比对。' if not sources else '已发现资讯尚未与本保单比对。'
        final_snapshot=self.snapshot(owner,policy_id)
        final_sources=self.sources(owner)
        if final_snapshot is None or final_snapshot[0]!=snapshot[0] or not self.auth_store.owns_policy(policy_id,owner) or {key:source['fingerprint'] for key,source in sources.items()}!={key:source['fingerprint'] for key,source in final_sources.items()}:
            return dict(status='not_compared',source_count=0,checked_count=0,matched_count=0,
                        not_matched_count=0,insufficient_count=0,failed_count=0,last_checked_at=None,
                        message='保单材料或归属已变化，请重新读取。'),[]
        return summary,events
