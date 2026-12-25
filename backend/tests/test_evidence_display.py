import json

import pytest

from app.schemas.document import ParsedDocument, PageText
from app.schemas.summary import SummaryCitation
from app.services.evidence_display import _Source, _references


def source(*pages, **kwargs):
    return _Source(ParsedDocument(policy_id='p', page_count=kwargs.get('count', len(pages)),
        total_characters=sum(map(len, pages)), needs_ocr=kwargs.get('ocr', False),
        pages=[PageText(page_number=i+1, text=t, character_count=len(t), has_text=bool(t))
               for i,t in enumerate(pages)]))


def cite(text, first=1, last=1):
    return SummaryCitation(evidence_id='E7', chunk_id='chunk', page_start=first,
        page_end=last, text='检索片段不是展示引文', excerpt=text)


def test_full_clause_keeps_conditions_exceptions_and_linked_clauses():
    s = source('第一条 等待期\n疾病等待期30日。\n意外不受等待期限制，但须满足第二条。\n'
        '第二条 责任条件\n仅限二级及以上公立医院普通部。\n第三条 终止\n期满终止。')
    c = cite('疾病等待期30日。')
    s.enrich(c)
    assert c.source_status == 'located'
    assert len(c.source_passages) == 2
    assert '但须满足第二条' in c.source_passages[0].text
    assert c.source_passages[1].related
    assert '仅限二级' in c.source_passages[1].text
    assert all(p.text in s.pages[p.page_start-1].text for p in c.source_passages)
    assert c.evidence_id == 'E7' and c.text == '检索片段不是展示引文'


def test_cross_page_clause_is_not_omitted_or_stitched():
    s = source('第三条 等待期\n等待期30日。', '但是意外不受此限制。\n第四条 续保\n不保证续保。')
    c = cite('等待期30日。')
    s.enrich(c)
    assert [p.page_start for p in c.source_passages] == [1,2]
    assert '但是意外' in c.source_passages[1].text
    assert '续保' not in c.source_passages[1].text


@pytest.mark.parametrize('excerpt', ['保费1280元', '', '不在当前保单中的句子'])
def test_table_and_unlocated_fallback_never_pretend_short_quote_is_complete(excerpt):
    s = source('保险公司\n虚构公司\n保费1280元\n缴费1年，每年1次。')
    c = cite(excerpt)
    s.enrich(c)
    assert c.source_status == ('page_context' if excerpt == '保费1280元' else 'unlocated')
    assert c.source_passages[0].text == s.pages[0].text


def test_reference_cycles_and_missing_references_are_explicit():
    s = source('第一条 保障\n适用第二条。\n第二条 条件\n适用第一条与第九条。')
    c = cite('适用第二条。')
    s.enrich(c)
    assert c.source_status == 'partial'
    assert len(c.source_passages) == 2


def test_decimal_premiums_are_not_clause_references():
    assert _references('保费1280.00元，比例0.8。') == set()
    assert _references('须符合本合同2.1条以及第三条。') == {'2.1', '第三条'}


@pytest.mark.parametrize('kwargs', [{'ocr':True}, {'count':3}])
def test_incomplete_source_is_marked(kwargs):
    s = source('第一条 保障\n赔付100元。', **kwargs)
    c = cite('赔付100元。')
    s.enrich(c)
    assert c.source_status == 'partial'


def test_separate_excerpt_segments_preserve_distinct_original_spans():
    s = source('第一条 保费\n保费100元。\n第二条 不相关\n其他说明。\n第三条 退保\n退还现金价值，但须扣款。')
    c = cite('保费100元。\n\n退还现金价值')
    s.enrich(c)
    assert len(c.source_passages) == 2
    assert not any('其他说明' in p.text for p in c.source_passages)
    assert '但须扣款' in c.source_passages[1].text


def test_same_word_on_wrong_page_is_not_matched():
    s = source('第一条 保障\n给付100元。', '第二条 退保\n给付200元。')
    c = cite('给付100元。', 2, 2)
    s.enrich(c)
    assert c.source_status == 'unlocated'
    assert c.source_passages[0].page_start == 2


def test_subclause_keeps_parent_prerequisites_and_sibling_exception():
    s = source('第二条 医疗责任\n必须先扣除其他补偿。\n2.1 报销比例\n按90%报销。\n2.2 例外\n特需费用除外。\n第三条 续保\n不保证续保。')
    c = cite('按90%报销。')
    s.enrich(c)
    text = '\n'.join(p.text for p in c.source_passages)
    assert '必须先扣除其他补偿' in text
    assert '特需费用除外' in text
    assert '续保' not in text


def test_referenced_article_keeps_its_subclause_exception():
    s = source('第一条 等待期\n等待期后须符合第二条。\n第二条 医疗责任\n必须扣除补偿。\n2.1 比例\n按90%。\n2.2 例外\n特需除外。\n第三条 续保\n续保另定。')
    c = cite('等待期后须符合第二条。')
    s.enrich(c)
    related = '\n'.join(p.text for p in c.source_passages if p.related)
    assert '必须扣除补偿' in related and '特需除外' in related


def test_full_table_does_not_promote_unrelated_row_reference_or_header():
    s = source('保费1280元\n医疗限额以第二条为准。\n第一条 性质\n医疗保险。',
        '第二条 医疗限额\n最高100万元，但扣除免赔额。')
    c = cite('保费1280元')
    s.enrich(c)
    assert not any(p.related for p in c.source_passages)
    c = cite('医疗限额以第二条为准。')
    s.enrich(c)
    related = '\n'.join(p.text for p in c.source_passages if p.related)
    assert '但扣除免赔额' in related and '医疗保险' not in related


def test_real_pingan_toc_split_heading_and_wingdings_chapter_boundary():
    # Exact native-text layout of the supplied 1810 terms, shortened around
    # unrelated surrounding text. This used to return both pages 1 and 4.
    s = source('阅读指引\n条款目录\n1.1 保险责任\n1.2 保险期间\n2.我们不保什么\n2.1 责任免除',
        '1.1\n保险责任\n在本合同保险期间内，我们承担如下保险责任。',
        '重大疾病名单继续。',
        '120、获得性血栓性血小板减少性紫癜\n1.2\n保险期间\n本合同的保险期间与主险合同相同，保险期间在保险单上载明。\n\n我们不保什么\n这部分讲的是我们不承担保险责任的情况。\n2.1\n责任免除\n故意伤害除外。')
    c = cite('本合同的保险期间与主险合同相同，保险期间在保险单上载明。',4,4)
    s.enrich(c)
    assert c.source_status == 'located'
    assert [(p.page_start,p.title) for p in c.source_passages] == [(4,'1.2 保险期间')]
    assert c.source_passages[0].text == '1.2\n保险期间\n本合同的保险期间与主险合同相同，保险期间在保险单上载明。'
    assert not any('我们不保什么' in p.text for p in c.source_passages)


def test_repeated_number_in_another_attachment_is_not_selected():
    s = source('1.2 保险期间\n本附件保险期间1年。\n2.1 免责\n其他约定。',
        '1.2 保险期间\n另一附件保险期间2年。\n2.1 免责\n其他约定。')
    c = cite('本附件保险期间1年。')
    s.enrich(c)
    assert len(c.source_passages)==1
    assert '2年' not in c.source_passages[0].text


def test_numeric_waiting_clause_keeps_parent_preamble_not_other_benefits():
    s = source('1.1\n保险责任\n在保险期间内，承担下列责任。\n1.1.1\n身故保险金\n身故给付。\n1.1.2\n等待期\n全残30日，重疾90日。意外伤害\n2导致上述情形无等待期。\n1.1.3\n全残责任\n另外责任。\n2 意外伤害指外来的突发事件。\n1.2\n保险期间\n与主险相同。')
    c = cite('全残30日，重疾90日。')
    s.enrich(c)
    direct = '\n'.join(p.text for p in c.source_passages if not p.related)
    assert '在保险期间内' in direct and '意外伤害' in direct
    assert '身故给付' not in direct and '另外责任' not in direct
    assert any(p.related and p.title.startswith('脚注2') for p in c.source_passages)


def test_only_a_directory_match_never_claims_located_body():
    s = source('条款目录\n1.2 保险期间\n2.1 免责\n3.1 保费')
    c = cite('1.2 保险期间')
    s.enrich(c)
    assert c.source_status == 'unlocated'


def test_cross_page_payment_keeps_continuation_but_moves_only_linked_footnote():
    s = source('3.1\n保险费的支付\n在保险费约定支付日\n14支付当\n5 毒品指法律规定的毒品。\n14 保险费约定支付日指合同约定的对应日。',
        '期应交保险费。不能单独支付。\n3.2\n宽限期\n宽限期60日。')
    c=cite('在保险费约定支付日\n14支付当')
    s.enrich(c)
    direct=[p for p in c.source_passages if not p.related]
    assert [p.page_start for p in direct]==[1,2]
    assert '期应交保险费' in direct[1].text
    assert not any('毒品指' in p.text or '对应日' in p.text for p in direct)
    assert [p.title for p in c.source_passages if p.related]==['脚注14 保险费约定支付日']
    assert all(p.text in s.pages[p.page_start-1].text for p in c.source_passages)


def test_referenced_annex_has_its_own_boundary_and_keeps_transitive_notes_nested():
    s=source('第一条 等待期\n须满足附表1。\n1 医院指合格医院。',
        '附表1：\n全残项目表\n医院\n1核验全部条件。\n附表2：\n其他项目表\n不相关内容。')
    c=cite('须满足附表1。')
    s.enrich(c)
    linked=[p for p in c.source_passages if p.related]
    assert any(p.title=='附表1 全残项目表' for p in linked)
    assert not any('不相关内容' in p.text for p in linked)
    note=next(p for p in linked if p.title.startswith('脚注1'))
    assert note.parent_title=='附表1 全残项目表'


@pytest.mark.parametrize('term,number',[('医院','1'),('TNM 分期','22')])
def test_explicit_appendix_inside_referenced_footnote_is_followed(term,number):
    s=source(f'第一条 等待期\n{term}\n{number}核验。\n{number} {term}：具体见附表1。',
        '附表1：\n医院名单\n仅限列明的机构。')
    c=cite(f'{term}\n{number}核验。')
    s.enrich(c)
    assert any(p.related and p.title=='附表1 医院名单' and '仅限列明' in p.text for p in c.source_passages)


def test_direct_quote_from_a_footnote_stays_a_direct_source():
    s=source('第一条 责任\n医院\n1核验。\n1 医院指合格的机构。')
    c=cite('医院指合格的机构。')
    s.enrich(c)
    assert c.source_status=='located'
    assert len(c.source_passages)==1
    assert c.source_passages[0].title=='脚注1 医院'
    assert c.source_passages[0].text=='1 医院指合格的机构。'


def test_annex_decimal_table_cells_do_not_cut_off_explanatory_notes():
    s=source('第一条 等待期\n须满足附表1。',
        '附表1：\n全残项目表\n全残项目完整列表。\n注：\n5、视力和视野\n低视力\n1\n0.3\n0.1',
        '后续视力行和全部注释。\n16、烧伤面积和烧伤深度：以严重者为准。',
        '附表2：\n其他项目表\n不相关附表。')
    c=cite('须满足附表1。')
    s.enrich(c)
    linked=[p for p in c.source_passages if p.title=='附表1 全残项目表']
    assert [p.page_start for p in linked]==[2,3]
    assert linked[-1].text.endswith('以严重者为准。')
    assert '0.3\n0.1' in linked[0].text
    assert not any('不相关附表' in p.text for p in linked)
