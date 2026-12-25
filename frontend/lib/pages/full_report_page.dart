import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../widgets/glass_back_button.dart';
import '../widgets/policy_summary_content.dart';
import 'policy_document_page.dart';
import 'policy_qa_page.dart';

class FullReportPage extends StatefulWidget {
  const FullReportPage({
    super.key,
    required this.policyId,
    this.summary,
    this.api,
  });

  final String policyId;
  final PolicySummary? summary;
  final PolicyApi? api;

  @override
  State<FullReportPage> createState() => _FullReportPageState();
}

class _FullReportPageState extends State<FullReportPage> {
  Color get _blue => AppPalette.current.ink;
  Color get _background => AppPalette.current.canvas;
  late final PolicyApi _api = widget.api ?? PolicyApi.instance;
  PolicySummary? _summary;
  String? _error;
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    _summary = widget.summary;
    if (_summary == null) _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final summary = await _api.getSummary(widget.policyId);
      if (!mounted) return;
      setState(() => _summary = summary);
    } catch (error) {
      if (!mounted) return;
      setState(
        () => _error = error is PolicyApiException
            ? error.userMessage
            : '报告加载失败，请稍后重试',
      );
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 430),
      child: Scaffold(
        backgroundColor: _background,
        appBar: AppBar(
          backgroundColor: _background,
          surfaceTintColor: Colors.transparent,
          automaticallyImplyLeading: false,
          leadingWidth: 72,
          leading: Padding(
            padding: const EdgeInsets.only(left: 12),
            child: Center(
              child: GlassBackButton(onPressed: () => Navigator.pop(context)),
            ),
          ),
          title: const Text(
            '保单体检报告',
            style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
          ),
          centerTitle: true,
        ),
        body: _loading && _summary == null
            ? const Center(child: CircularProgressIndicator())
            : _summary == null
            ? _Failure(message: _error ?? '尚无可展示的报告', onRetry: _load)
            : ListView(
                padding: const EdgeInsets.fromLTRB(20, 12, 20, 36),
                children: [
                  _ReportHeader(summary: _summary!),
                  PolicySummaryContent(
                    policyId: widget.policyId,
                    summary: _summary!,
                    api: _api,
                  ),
                  const SizedBox(height: 24),
                  SizedBox(
                    height: 52,
                    child: FilledButton.icon(
                      onPressed: () => Navigator.push(
                        context,
                        MaterialPageRoute(
                          builder: (_) => PolicyQaPage(
                            policyId: widget.policyId,
                            api: _api,
                          ),
                        ),
                      ),
                      style: FilledButton.styleFrom(backgroundColor: _blue),
                      icon: const Icon(Icons.chat_bubble_outline_rounded),
                      label: const Text('问这份保单'),
                    ),
                  ),
                  const SizedBox(height: 10),
                  SizedBox(
                    height: 50,
                    child: OutlinedButton.icon(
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
                      label: const Text('查看原始合同'),
                    ),
                  ),
                ],
              ),
      ),
    ),
  );
}

class _ReportHeader extends StatelessWidget {
  const _ReportHeader({required this.summary});
  final PolicySummary summary;

  @override
  Widget build(BuildContext context) {
    final fact = summary.basicInfo.productName;
    final title =
        fact.status == 'found' && (fact.value?.trim().isNotEmpty ?? false)
        ? fact.value!.trim()
        : '这份保单';
    return Container(
      padding: const EdgeInsets.all(22),
      decoration: BoxDecoration(
        gradient: LinearGradient(
          colors: [AppPalette.current.soft, AppPalette.current.surface],
        ),
        borderRadius: BorderRadius.circular(22),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            Icons.fact_check_outlined,
            color: AppPalette.current.ink,
            size: 29,
          ),
          const SizedBox(height: 12),
          Text(
            title,
            style: const TextStyle(fontSize: 23, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 9),
          Text(
            '以下内容来自合同摘要。未找到或不明确的信息会如实标注，请结合引用原文核对。',
            style: TextStyle(
              fontSize: 14,
              height: 1.55,
              color: AppPalette.current.muted,
            ),
          ),
        ],
      ),
    );
  }
}

class _Failure extends StatelessWidget {
  const _Failure({required this.message, required this.onRetry});
  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) => Center(
    child: Padding(
      padding: const EdgeInsets.all(28),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            Icons.cloud_off_outlined,
            size: 44,
            color: AppPalette.current.muted,
          ),
          const SizedBox(height: 14),
          Text(message, textAlign: TextAlign.center),
          const SizedBox(height: 16),
          OutlinedButton(onPressed: onRetry, child: const Text('重新加载')),
        ],
      ),
    ),
  );
}
