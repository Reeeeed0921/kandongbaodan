import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../pages/policy_document_page.dart';
import 'policy_evidence_sheet.dart';

class PolicySummaryContent extends StatelessWidget {
  const PolicySummaryContent({
    super.key,
    required this.policyId,
    required this.summary,
    this.api,
  });

  final String policyId;
  final PolicySummary summary;
  final PolicyApi? api;

  Color get _ink => AppPalette.current.ink;
  Color get _muted => AppPalette.current.muted;

  void _showEvidence(
    BuildContext context,
    String title,
    List<PolicyCitation> citations, [
    String conclusion = '',
  ]) {
    showPolicyEvidenceSheet(
      context,
      title: '$title · 合同依据',
      conclusion: conclusion,
      citations: citations,
      policyId: policyId,
      api: api,
      onOpenCitation: (citation) => Navigator.push(
        context,
        MaterialPageRoute(
          builder: (_) => PolicyDocumentPage(
            policyId: policyId,
            api: api,
            preferOriginalLayout: citation.preferOriginalLayout,
            initialPage: citation.navigationPage > 0
                ? citation.navigationPage
                : null,
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      _heading('基本信息'),
      _section([
        _fact(context, '产品名称', summary.basicInfo.productName),
        _fact(context, '保险公司', summary.basicInfo.insurer),
        _fact(
          context,
          '保险类型',
          summary.basicInfo.insuranceType,
          insuranceType: true,
        ),
      ]),
      _heading('缴费情况'),
      _section([
        _fact(context, '保费', summary.payment.premium),
        _fact(context, '缴费期限', summary.payment.paymentPeriod),
        _fact(context, '缴费频率', summary.payment.paymentFrequency),
      ]),
      _heading('期间与时效'),
      _section([
        _fact(context, '保险期间', summary.coveragePeriods.insurancePeriod),
        _fact(context, '等待期', summary.coveragePeriods.waitingPeriod),
        _fact(context, '宽限期', summary.coveragePeriods.gracePeriod),
        _fact(context, '犹豫期', summary.coveragePeriods.coolingOffPeriod),
      ]),
      _heading('主要保障'),
      _items(context, summary.majorCoverages, '没有提取到可核对的主要保障条目'),
      _heading('主要免责'),
      _items(context, summary.majorExclusions, '没有提取到可核对的主要免责条目'),
      _heading('退保与现金价值'),
      _section([
        _fact(context, '退保规则', summary.surrender.rule),
        _fact(context, '现金价值', summary.surrender.cashValue),
        _fact(context, '犹豫期内解除合同', summary.surrender.coolingOffEffect),
      ]),
      _heading('需要留意的合同条款'),
      if (summary.attentionItems.isEmpty)
        _empty('当前摘要没有列出特别提示事项。')
      else
        for (final item in summary.attentionItems) ...[
          _attention(context, item),
          const SizedBox(height: 10),
        ],
    ],
  );

  Widget _heading(String title) => Padding(
    padding: const EdgeInsets.fromLTRB(2, 22, 0, 12),
    child: Text(
      title,
      style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: _ink),
    ),
  );

  Widget _section(List<Widget> children) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 3),
    decoration: BoxDecoration(
      color: AppPalette.current.surface,
      borderRadius: BorderRadius.circular(19),
      border: Border.all(color: AppPalette.current.stroke),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < children.length; i++) ...[
          if (i > 0) Divider(height: 1, color: AppPalette.current.stroke),
          children[i],
        ],
      ],
    ),
  );

  Widget _fact(
    BuildContext context,
    String label,
    SummaryFact fact, {
    bool insuranceType = false,
  }) {
    final raw = fact.value?.trim() ?? '';
    final found = fact.status == 'found' && raw.isNotEmpty;
    final value = found
        ? (insuranceType ? policyInsuranceTypeLabel(raw) : raw)
        : _factStatusLabel(fact.status);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: TextStyle(fontSize: 13, color: _muted)),
          const SizedBox(height: 6),
          Text(
            value,
            style: TextStyle(
              fontSize: 17,
              fontWeight: FontWeight.w600,
              color: found ? _ink : _muted,
              height: 1.4,
            ),
          ),
          if (fact.displayExplanation.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              fact.displayExplanation.trim(),
              style: TextStyle(fontSize: 13, height: 1.5, color: _muted),
            ),
          ],
          if (fact.citations.isNotEmpty)
            _evidenceButton(
              context,
              label,
              fact.citations,
              '$value\n${fact.displayExplanation}',
            ),
        ],
      ),
    );
  }

  Widget _items(BuildContext context, List<SummaryItem> items, String empty) {
    if (items.isEmpty) return _empty(empty);
    return Column(
      children: [
        for (final item in items) ...[
          _card(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  item.title,
                  style: TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.bold,
                    color: _ink,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  item.summary,
                  style: TextStyle(fontSize: 14, height: 1.6, color: _ink),
                ),
                if (item.displayConditions.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  for (final condition in item.displayConditions)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: Text(
                        '• $condition',
                        style: TextStyle(
                          fontSize: 13,
                          height: 1.5,
                          color: _muted,
                        ),
                      ),
                    ),
                ],
                if (item.citations.isNotEmpty)
                  _evidenceButton(
                    context,
                    item.title,
                    item.citations,
                    item.summary,
                  ),
              ],
            ),
          ),
          const SizedBox(height: 10),
        ],
      ],
    );
  }

  Widget _attention(BuildContext context, AttentionItem item) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(17),
    decoration: BoxDecoration(
      color: AppPalette.current.soft,
      borderRadius: BorderRadius.circular(18),
      border: Border.all(color: AppPalette.current.stroke),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          item.title,
          style: TextStyle(
            fontSize: 16,
            fontWeight: FontWeight.bold,
            color: _ink,
          ),
        ),
        const SizedBox(height: 8),
        Text(
          item.displayExplanation,
          style: TextStyle(fontSize: 14, height: 1.6, color: _ink),
        ),
        if (item.citations.isNotEmpty)
          _evidenceButton(
            context,
            item.title,
            item.citations,
            item.displayExplanation,
          ),
      ],
    ),
  );

  Widget _evidenceButton(
    BuildContext context,
    String label,
    List<PolicyCitation> citations, [
    String conclusion = '',
  ]) => TextButton.icon(
    onPressed: () => _showEvidence(context, label, citations, conclusion),
    icon: const Icon(Icons.menu_book_outlined, size: 17),
    label: Text('查看合同依据 · ${citations.length} 条'),
    style: TextButton.styleFrom(
      padding: EdgeInsets.zero,
      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
    ),
  );

  Widget _card({required Widget child}) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(17),
    decoration: BoxDecoration(
      color: AppPalette.current.surface,
      borderRadius: BorderRadius.circular(18),
      border: Border.all(color: AppPalette.current.stroke),
    ),
    child: child,
  );

  Widget _empty(String message) => _card(
    child: Text(message, style: TextStyle(color: _muted, height: 1.5)),
  );
}

String _factStatusLabel(String status) => switch (status) {
  'not_found' => '合同中未找到',
  'unclear' => '合同表述不明确',
  'not_applicable' => '不适用',
  'missing_material' => '需补充材料',
  'check_failed' => '检查未完成',
  'conflict' => '合同约定需核对',
  _ => '待核对',
};
