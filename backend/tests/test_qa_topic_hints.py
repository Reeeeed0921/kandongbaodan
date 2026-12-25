import hashlib,json
from pathlib import Path
import pytest
from app.config import settings
from app.services.qa_topic_hints import cached_topic_hints

def cache(tmp_path,monkeypatch,*,owner='p',quote='本合同保险期间与主险相同。',citation_page=4):
    parsed=tmp_path/'parsed';summaries=tmp_path/'summaries'
    monkeypatch.setattr(settings,'parsed_dir',parsed);monkeypatch.setattr(settings,'summaries_dir',summaries)
    folder=parsed/'p';folder.mkdir(parents=True);summaries.mkdir()
    (folder/'parsed.json').write_text('{}',encoding='utf-8')
    text='1.2 保险期间\n本合同保险期间与主险相同。'
    chunks={'policy_id':'p','source_file':'original.pdf','chunk_count':1,'chunk_size':800,'chunk_overlap':120,
        'chunks':[{'chunk_id':'c','text':text,'character_count':len(text),'page_start':4,'page_end':4}]}
    (folder/'chunks.json').write_text(json.dumps(chunks,ensure_ascii=False),encoding='utf-8')
    digest=hashlib.sha256()
    for name in ['parsed.json','chunks.json']:
        digest.update(name.encode());digest.update((folder/name).read_bytes())
    empty={'status':'not_found','value':None,'explanation':''}
    fact={'status':'found','value':'GENERATED_VALUE_IS_NOT_EVIDENCE','explanation':'GENERATED_DESCRIPTION',
        'citations':[{'evidence_id':'E9','page_start':citation_page,'page_end':citation_page,'chunk_id':'c','text':'UNUSED','excerpt':quote}]}
    entry={'source_fingerprint':digest.hexdigest(),'summary':{'policy_id':owner,
        'basic_info':dict.fromkeys(['product_name','insurer','insurance_type'],empty),
        'payment':dict.fromkeys(['premium','payment_period','payment_frequency'],empty),
        'coverage_periods':{'insurance_period':fact,**dict.fromkeys(['waiting_period','grace_period','cooling_off_period'],empty)},
        'surrender':dict.fromkeys(['rule','cash_value','cooling_off_effect'],empty)}}
    (summaries/'p.json').write_text(json.dumps(entry,ensure_ascii=False),encoding='utf-8')
    return folder

def test_only_verified_original_chunk_is_used_not_generated_summary_values(tmp_path,monkeypatch):
    cache(tmp_path,monkeypatch)
    hints=cached_topic_hints('p')
    assert hints['period'][0].page_start==4
    assert hints['period'][0].text=='1.2 保险期间\n本合同保险期间与主险相同。'
    assert 'GENERATED' not in hints['period'][0].text

def test_changed_source_disables_stale_hint(tmp_path,monkeypatch):
    folder=cache(tmp_path,monkeypatch)
    (folder/'parsed.json').write_text('{"changed":true}',encoding='utf-8')
    assert cached_topic_hints('p')=={}

@pytest.mark.parametrize('kwargs',[{'owner':'other'},{'quote':'编造的一句原文'},{'citation_page':3}])
def test_mismatched_owner_quote_or_page_never_becomes_qa_evidence(tmp_path,monkeypatch,kwargs):
    cache(tmp_path,monkeypatch,**kwargs)
    assert cached_topic_hints('p')=={}
