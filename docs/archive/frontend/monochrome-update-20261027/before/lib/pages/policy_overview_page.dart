import 'package:flutter/material.dart';

import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../widgets/glass_back_button.dart';
import '../widgets/policy_evidence_sheet.dart';
import 'analysis_progress_page.dart';
import 'full_report_page.dart';
import 'policy_document_page.dart';
import 'policy_qa_page.dart';

class PolicyOverviewPage extends StatefulWidget {
  const PolicyOverviewPage({
    super.key,
    required this.policyId,
    this.initialSummary,
    this.initialQuestion,
    this.api,
  });
  final String policyId;
  final PolicySummary? initialSummary;
  final String? initialQuestion;
  final PolicyApi? api;

  @override
  State<PolicyOverviewPage> createState() => _PolicyOverviewPageState();
}

class _PolicyOverviewPageState extends State<PolicyOverviewPage> {
  PolicySummary? _summary;
  String? _error;
  bool _loading = false;
  bool _openedQuestion = false;
  bool _notReady = false;
  PolicyApi get _api => widget.api ?? PolicyApi.instance;

  @override
  void initState() {
    super.initState();
    _summary = widget.initialSummary;
    if (_summary == null) {
      _load();
    } else {
      _openInitialQuestion();
    }
  }

  void _openInitialQuestion() {
    final question = widget.initialQuestion?.trim();
    if (_openedQuestion || question == null || question.isEmpty) return;
    _openedQuestion = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _ask(question);
    });
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
      _notReady = false;
    });
    try {
      final summary = await _api.getSummary(widget.policyId);
      if (!mounted) return;
      setState(() => _summary = summary);
      _openInitialQuestion();
    } on PolicyApiException catch (error) {
      if (mounted) {
        setState(() {
          _error = error.userMessage;
          _notReady = error.statusCode == 409;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _error = '暂时无法读取保单摘要');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _ask([String? question]) => Navigator.push(
    context,
    MaterialPageRoute(
      builder: (_) => PolicyQaPage(
        policyId: widget.policyId,
        initialQuestion: question,
        api: _api,
      ),
    ),
  );

  void _evidence(String title, List<PolicyCitation> citations) =>
      showPolicyEvidenceSheet(
        context,
        title: '$title · 合同依据',
        citations: citations,
        onOpenCitation: (citation) => Navigator.push(
          context,
          MaterialPageRoute(
            builder: (_) => PolicyDocumentPage(
              policyId: widget.policyId,
              initialPage: citation.pageStart,
              api: _api,
            ),
          ),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final summary = _summary;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: const Color(0xFFF6F8FB),
          appBar: AppBar(
            title: const Text(
              '保单总览',
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
            ),
            backgroundColor: const Color(0xFFF6F8FB),
            surfaceTintColor: Colors.transparent,
            leadingWidth: 72,
            leading: Padding(
              padding: const EdgeInsets.only(left: 12),
              child: Center(
                child: GlassBackButton(onPressed: () => Navigator.pop(context)),
              ),
            ),
          ),
          body: _loading && summary == null
              ? const Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      CircularProgressIndicator(),
                      SizedBox(height: 18),
                      Text('正在整理保单摘要，请稍候'),
                    ],
                  ),
                )
              : summary == null
              ? ListView(
                  padding: const EdgeInsets.all(24),
                  children: [
                    Text(
                      _error ?? '暂无可查看的摘要',
                      style: const TextStyle(height: 1.7),
                    ),
                    const SizedBox(height: 16),
                    FilledButton(onPressed: _load, child: const Text('重新加载')),
                    if (_notReady)
                      TextButton(
                        onPressed: () => Navigator.pushReplacement(
                          context,
                          MaterialPageRoute(
                            builder: (_) => AnalysisProgressPage(
                              existingPolicy: PolicyRecord(
                                policyId: widget.policyId,
                                originalFilename: '这份保单',
                                status: 'processing',
                              ),
                              api: _api,
                            ),
                          ),
                        ),
                        child: const Text('查看处理进度'),
                      )
                    else
                      TextButton(
                        onPressed: () => _ask(),
                        child: const Text('先问这份保单'),
                      ),
                  ],
                )
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(
                    padding: const EdgeInsets.fromLTRB(20, 12, 20, 32),
                    children: [
                      Container(
                        padding: const EdgeInsets.all(22),
                        decoration: BoxDecoration(
                          gradient: const LinearGradient(
                            colors: [Color(0xFFE5F2FF), Color(0xFFF0EBFF)],
                          ),
                          borderRadius: BorderRadius.circular(22),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Icon(
                              Icons.verified_user_outlined,
                              color: Color(0xFF168BFF),
                              size: 32,
                            ),
                            const SizedBox(height: 14),
                            Text(
                              _value(summary.basicInfo.productName),
                              style: const TextStyle(
                                fontSize: 23,
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                            const SizedBox(height: 8),
                            Text(
                              _value(summary.basicInfo.insurer),
                              style: const TextStyle(color: Color(0xFF53647B)),
                            ),
                            const SizedBox(height: 12),
                            const Text(
                              '根据上传合同生成 · 点击依据可核对原文',
                              style: TextStyle(
                                fontSize: 13,
                                height: 1.5,
                                color: Color(0xFF53647B),
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 20),
                      FilledButton.icon(
                        onPressed: () => _ask(),
                        icon: const Icon(Icons.auto_awesome_outlined),
                        label: const Text('问这份保单'),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size.fromHeight(50),
                        ),
                      ),
                      const SizedBox(height: 10),
                      OutlinedButton.icon(
                        onPressed: () => Navigator.push(
                          context,
                          MaterialPageRoute(
                            builder: (_) => FullReportPage(
                              policyId: widget.policyId,
                              summary: summary,
                              api: _api,
                            ),
                          ),
                        ),
                        icon: const Icon(Icons.fact_check_outlined),
                        label: const Text('查看完整体检报告'),
                      ),
                      _fact('保费', summary.payment.premium),
                      _fact('缴费期限', summary.payment.paymentPeriod),
                      _fact('保险期间', summary.coveragePeriods.insurancePeriod),
                      _fact('等待期', summary.coveragePeriods.waitingPeriod),
                      _itemSection('主要保障', summary.majorCoverages),
                      _itemSection('主要免责', summary.majorExclusions),
                      _fact('退保规则', summary.surrender.rule),
                      if (summary.attentionItems.isNotEmpty) ...[
                        const SizedBox(height: 20),
                        const Text(
                          '需要留意',
                          style: TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        for (final item in summary.attentionItems)
                          Card(
                            color: const Color(0xFFFFFAF0),
                            child: Padding(
                              padding: const EdgeInsets.all(16),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    item.title,
                                    style: const TextStyle(
                                      fontWeight: FontWeight.bold,
                                    ),
                                  ),
                                  const SizedBox(height: 8),
                                  Text(
                                    item.explanation,
                                    style: const TextStyle(height: 1.6),
                                  ),
                                  if (item.citations.isNotEmpty)
                                    TextButton(
                                      onPressed: () =>
                                          _evidence(item.title, item.citations),
                                      child: const Text('查看合同依据'),
                                    ),
                                ],
                              ),
                            ),
                          ),
                      ],
                      const SizedBox(height: 20),
                      OutlinedButton.icon(
                        onPressed: () => Navigator.push(
                          context,
                          MaterialPageRoute(
                            builder: (_) => PolicyDocumentPage(
                              policyId: widget.policyId,
                              api: _api,
                            ),
                          ),
                        ),
                        icon: const Icon(Icons.description_outlined),
                        label: const Text('查看原始保险合同'),
                      ),
                      if (_error != null)
                        Padding(
                          padding: const EdgeInsets.only(top: 12),
                          child: Text(
                            _error!,
                            style: const TextStyle(color: Colors.red),
                          ),
                        ),
                    ],
                  ),
                ),
        ),
      ),
    );
  }

  Widget _fact(String title, SummaryFact fact) => Card(
    elevation: 0,
    color: Colors.white,
    margin: const EdgeInsets.only(top: 16),
    child: Padding(
      padding: const EdgeInsets.all(18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: const TextStyle(color: Colors.black54)),
          const SizedBox(height: 7),
          Text(
            _value(fact),
            style: const TextStyle(
              fontSize: 18,
              fontWeight: FontWeight.w600,
              height: 1.5,
            ),
          ),
          if (fact.explanation.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                fact.explanation,
                style: const TextStyle(
                  fontSize: 14,
                  height: 1.6,
                  color: Colors.black54,
                ),
              ),
            ),
          if (fact.citations.isNotEmpty)
            TextButton.icon(
              onPressed: () => _evidence(title, fact.citations),
              icon: const Icon(Icons.menu_book_outlined, size: 18),
              label: const Text('查看合同依据'),
            ),
        ],
      ),
    ),
  );

  Widget _itemSection(String title, List<SummaryItem> items) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const SizedBox(height: 22),
      Text(
        title,
        style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
      ),
      if (items.isEmpty)
        const Padding(
          padding: EdgeInsets.only(top: 12),
          child: Text(
            '当前合同摘要中未提取到相关条目',
            style: TextStyle(color: Colors.black54),
          ),
        ),
      for (final item in items)
        Card(
          elevation: 0,
          color: Colors.white,
          margin: const EdgeInsets.only(top: 12),
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  item.title,
                  style: const TextStyle(
                    fontWeight: FontWeight.bold,
                    fontSize: 17,
                  ),
                ),
                const SizedBox(height: 8),
                Text(item.summary, style: const TextStyle(height: 1.6)),
                for (final condition in item.conditions)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(
                      '• $condition',
                      style: const TextStyle(
                        color: Colors.black54,
                        height: 1.5,
                      ),
                    ),
                  ),
                if (item.citations.isNotEmpty)
                  TextButton(
                    onPressed: () => _evidence(item.title, item.citations),
                    child: const Text('查看合同依据'),
                  ),
              ],
            ),
          ),
        ),
    ],
  );
}

String _value(SummaryFact fact) {
  if (fact.isFound && (fact.value?.trim().isNotEmpty ?? false)) {
    return fact.value!.trim();
  }
  return switch (fact.status) {
    'not_found' => '合同中未找到',
    'unclear' => '合同表述不明确',
    'not_applicable' => '不适用',
    _ => '待核对',
  };
}
