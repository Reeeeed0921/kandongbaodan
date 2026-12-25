import 'package:flutter_test/flutter_test.dart';
import 'package:policy_lens/models/policy_models.dart';

void main() {
  Map<String, Object?> fact(String status, {String? value}) => {
    'status': status,
    'value': value,
    'explanation': status == 'not_found' ? '合同中未找到' : '',
    'citation_ids': status == 'found' ? ['E1'] : <String>[],
    'citations': status == 'found'
        ? [
            {
              'evidence_id': 'E1',
              'chunk_id': 'chunk-1',
              'page_start': 3,
              'page_end': 4,
              'text': '合同原文',
            },
          ]
        : <Object>[],
  };

  test('parses a complete summary without inventing missing facts', () {
    final summary = PolicySummary.fromJson({
      'policy_id': 'policy-1',
      'summary_schema_version': 1,
      'generated_at': '2026-10-12T10:00:00Z',
      'basic_info': {
        'product_name': fact('found', value: '示例保险'),
        'insurer': fact('not_found'),
        'insurance_type': fact('unclear'),
      },
      'payment': {
        'premium': fact('not_found'),
        'payment_period': fact('found', value: '20 年'),
        'payment_frequency': fact('not_found'),
      },
      'coverage_periods': {
        'insurance_period': fact('found', value: '终身'),
        'waiting_period': fact('not_found'),
        'grace_period': fact('not_found'),
        'cooling_off_period': fact('not_found'),
      },
      'major_coverages': [
        {
          'title': '重大疾病',
          'summary': '依合同约定给付',
          'conditions': ['确诊'],
          'citation_ids': ['E1'],
          'citations': (fact('found', value: 'x')['citations'] as List),
        },
      ],
      'major_exclusions': <Object>[],
      'surrender': {
        'rule': fact('found', value: '可申请解除合同'),
        'cash_value': fact('not_found'),
        'cooling_off_effect': fact('not_found'),
      },
      'attention_items': [
        {
          'type': 'waiting_period',
          'title': '等待期',
          'explanation': '需进一步核对',
          'citation_ids': ['E1'],
          'citations': (fact('found', value: 'x')['citations'] as List),
        },
      ],
    });

    expect(summary.policyId, 'policy-1');
    expect(summary.basicInfo.productName.value, '示例保险');
    expect(summary.basicInfo.productName.citations.single.pageLabel, '第 3–4 页');
    expect(summary.basicInfo.insurer.status, 'not_found');
    expect(summary.basicInfo.insurer.value, isNull);
    expect(summary.payment.paymentPeriod.value, '20 年');
    expect(summary.majorCoverages.single.conditions.single, '确诊');
    expect(summary.attentionItems.single.type, 'waiting_period');
  });

  test('parses answer citations without text and document pages', () {
    final answer = PolicyAnswer.fromJson({
      'policy_id': 'p1',
      'query': '等待期多久？',
      'answer': '证据不足',
      'insufficient_evidence': true,
      'citations': [
        {'evidence_id': 'E2', 'chunk_id': 'c2', 'page_start': 2, 'page_end': 2},
      ],
    });
    final document = SourceDocument.fromJson({
      'policy_id': 'p1',
      'page_count': 2,
      'pages': [
        {'page_number': 1, 'text': '首页'},
        {'page_number': 2, 'text': '合同正文'},
      ],
    });

    expect(answer.insufficientEvidence, isTrue);
    expect(answer.citations.single.text, isEmpty);
    expect(answer.citations.single.pageLabel, '第 2 页');
    expect(document.pageCount, 2);
    expect(document.pages.last.text, '合同正文');
  });

  test('parses policy lifecycle and claim verdict', () {
    final record = PolicyRecord.fromJson({
      'policy_id': 'p1',
      'original_filename': '保险合同.pdf',
      'status': 'processing',
      'stage': 'parse',
      'uploaded_at': '2026-10-12T10:00:00Z',
      'attachment_count': 2,
    });
    final status = PolicyStatus.fromJson({
      'policy_id': 'p1',
      'status': 'ready',
      'stage': 'ready',
      'error': null,
      'updated_at': 1791799200.5,
    });
    final claim = PolicyClaimResult.fromJson({
      'policy_id': 'p1',
      'claim': '可以报销所有费用',
      'claim_type': 'coverage',
      'verdict': 'supported_with_conditions',
      'reason_codes': ['deductible'],
      'explanation': '有免赔额限制',
      'conditions': ['扣除免赔额'],
      'citation_ids': ['E1'],
      'citations': <Object>[],
    });

    expect(record.originalFilename, '保险合同.pdf');
    expect(record.attachmentCount, 2);
    expect(record.isReady, isFalse);
    expect(status.isReady, isTrue);
    expect(
      status.updatedAt,
      DateTime.fromMillisecondsSinceEpoch(1791799200500, isUtc: true),
    );
    expect(claim.verdict, 'supported_with_conditions');
    expect(claim.conditions.single, '扣除免赔额');
  });
}
