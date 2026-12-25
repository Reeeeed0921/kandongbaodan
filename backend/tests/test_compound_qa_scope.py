from unittest.mock import Mock
import pytest
from app.services.rag_pipeline import RAGPipeline
from app.llm.fake import FakeAnswerGenerator
from app.schemas.retrieval import RerankedResult

def hit(cid,text,page,policy='p'):
    return RerankedResult(chunk_id=cid,policy_id=policy,text=text,page_start=page,page_end=page,
        retrieval_score=1,retrieval_rank=1,reranker_score=1,rerank_rank=1)

def test_compound_question_retains_this_contract_period_not_only_waived_contract_scope():
    waived=hit('waived','1.1.6 被豁免的约定保险合同须为保险期间大于1年的合同。',3)
    payment=hit('payment','3.1 实际保费和交费期间在个人保险单上载明。',5)
    period=hit('period','1.2 本合同保险期间与主险合同相同，在保险单上载明。',4)
    retrieval=Mock()
    retrieval.retrieve_reranked.side_effect=[[waived],[payment],[period]]
    pipeline=RAGPipeline(retrieval,generator=FakeAnswerGenerator())
    pipeline.ask('p','我每年交多少钱、交多少年和保险期间到哪天？')
    citations={c.chunk_id:c for c in pipeline.last_pack.evidences}
    assert citations['period'].page_start==4
    assert '本合同保险期间与主险合同相同' in citations['period'].text
    assert 'payment' in citations and 'waived' in citations
    assert len({c.evidence_id for c in citations.values()})==3

def test_supplemental_topic_cannot_cross_policy_boundary():
    retrieval=Mock()
    retrieval.retrieve_reranked.side_effect=[
        [hit('first','本合同的原始检索证据。',1)],
        [hit('pay','保险费按保险单载明。',5)],
        [hit('foreign','别人的合同期间。',4,'other')],
    ]
    pipeline=RAGPipeline(retrieval,generator=FakeAnswerGenerator())
    with pytest.raises(ValueError,match='policy_id mismatch'):
        pipeline.ask('p','保费和保险期间是什么？')
