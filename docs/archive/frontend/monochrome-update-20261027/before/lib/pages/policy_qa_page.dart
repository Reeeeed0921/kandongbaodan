import 'package:flutter/material.dart';

import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../widgets/glass_back_button.dart';
import '../widgets/policy_evidence_sheet.dart';
import 'policy_document_page.dart';

class PolicyQaPage extends StatefulWidget {
  const PolicyQaPage({
    super.key,
    required this.policyId,
    this.initialQuestion,
    this.api,
  });
  final String policyId;
  final String? initialQuestion;
  final PolicyApi? api;

  @override
  State<PolicyQaPage> createState() => _PolicyQaPageState();
}

class _Exchange {
  _Exchange(this.question, this.isClaim);
  final String question;
  final bool isClaim;
  String? answer;
  String? error;
  String? verdict;
  bool insufficient = false;
  List<String> conditions = [];
  List<PolicyCitation> citations = [];
}

class _PolicyQaPageState extends State<PolicyQaPage> {
  static const _background = Color(0xFFF6F8FB);
  late final PolicyApi _api = widget.api ?? PolicyApi.instance;
  final _controller = TextEditingController();
  final _scrollController = ScrollController();
  final List<_Exchange> _messages = [];
  bool _loading = false;
  bool _isClaim = false;

  @override
  void initState() {
    super.initState();
    final initial = widget.initialQuestion?.trim();
    if (initial != null && initial.isNotEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _send(initial);
      });
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    _scrollController.dispose();
    super.dispose();
  }

  Future<void> _send([String? quickQuestion]) async {
    final question = (quickQuestion ?? _controller.text).trim();
    if (_loading || question.isEmpty) return;
    if (question.length > (_isClaim ? 500 : 2000)) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(_isClaim ? '请将需要核对的说法控制在 500 字以内' : '请将问题控制在 2000 字以内'),
        ),
      );
      return;
    }
    final exchange = _Exchange(question, _isClaim);
    _controller.clear();
    FocusScope.of(context).unfocus();
    setState(() => _messages.add(exchange));
    await _request(exchange);
  }

  Future<void> _request(_Exchange exchange) async {
    if (_loading) return;
    setState(() {
      _loading = true;
      exchange.error = null;
    });
    _scrollToBottom();
    try {
      if (exchange.isClaim) {
        final result = await _api.verifyClaim(
          widget.policyId,
          exchange.question,
        );
        if (!mounted) return;
        setState(() {
          exchange.answer = result.explanation;
          exchange.verdict = result.verdict;
          exchange.conditions = result.conditions;
          exchange.citations = result.citations;
        });
      } else {
        final result = await _api.ask(widget.policyId, exchange.question);
        if (!mounted) return;
        setState(() {
          exchange.answer = result.answer;
          exchange.insufficient = result.insufficientEvidence;
          exchange.citations = result.citations;
        });
      }
    } catch (error) {
      if (!mounted) return;
      setState(
        () => exchange.error = error is PolicyApiException
            ? error.userMessage
            : '暂时未能取得回答，请重试',
      );
    } finally {
      if (mounted) {
        setState(() => _loading = false);
        _scrollToBottom();
      }
    }
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scrollController.hasClients) return;
      _scrollController.animateTo(
        _scrollController.position.maxScrollExtent,
        duration: const Duration(milliseconds: 200),
        curve: Curves.easeOut,
      );
    });
  }

  void _openDocument([int? page]) => Navigator.push(
    context,
    MaterialPageRoute(
      builder: (_) => PolicyDocumentPage(
        policyId: widget.policyId,
        initialPage: page,
        api: _api,
      ),
    ),
  );

  static String _verdictLabel(String verdict) => switch (verdict) {
    'supported' => '合同支持该说法',
    'supported_with_conditions' => '满足条件时支持',
    'partially_supported' => '部分支持',
    'contradicted' => '与合同约定不符',
    'not_found' => '未找到相关合同依据',
    'unclear' => '合同表述不明确',
    'not_verifiable' => '无法仅凭合同核实',
    _ => '需结合合同核对',
  };

  @override
  Widget build(BuildContext context) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 430),
      child: Scaffold(
        backgroundColor: _background,
        appBar: AppBar(
          backgroundColor: _background,
          automaticallyImplyLeading: false,
          leadingWidth: 64,
          leading: Center(
            child: GlassBackButton(onPressed: () => Navigator.pop(context)),
          ),
          title: const Text(
            '问这份保单',
            style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
          ),
          actions: [
            IconButton(
              tooltip: '查看原始合同',
              onPressed: _openDocument,
              icon: const Icon(Icons.description_outlined),
            ),
          ],
        ),
        body: SafeArea(
          top: false,
          child: Column(
            children: [
              Expanded(
                child: ListView(
                  controller: _scrollController,
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
                  children: [
                    if (_messages.isEmpty) ...[
                      const Text(
                        '根据当前合同回答，并提供可核对的依据。',
                        style: TextStyle(color: Color(0xFF607087), height: 1.6),
                      ),
                      const SizedBox(height: 20),
                      for (final question in [
                        '保费和缴费期限是什么？',
                        '哪些情况不能赔？',
                        '退保有哪些约定？',
                      ])
                        Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: OutlinedButton(
                            onPressed: _loading ? null : () => _send(question),
                            child: Text(question),
                          ),
                        ),
                    ],
                    for (final message in _messages) _message(message),
                    if (_loading)
                      const Padding(
                        padding: EdgeInsets.all(16),
                        child: Row(
                          children: [
                            SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            ),
                            SizedBox(width: 12),
                            Expanded(child: Text('正在核对合同依据…')),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
              Container(
                color: Colors.white,
                padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    SegmentedButton<bool>(
                      segments: const [
                        ButtonSegment(value: false, label: Text('合同问答')),
                        ButtonSegment(value: true, label: Text('核对说法')),
                      ],
                      selected: {_isClaim},
                      onSelectionChanged: _loading
                          ? null
                          : (selection) =>
                                setState(() => _isClaim = selection.first),
                    ),
                    const SizedBox(height: 8),
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        Expanded(
                          child: TextField(
                            controller: _controller,
                            minLines: 1,
                            maxLines: 3,
                            maxLength: _isClaim ? 500 : 2000,
                            decoration: InputDecoration(
                              hintText: _isClaim ? '输入需要核对的说法' : '输入关于这份合同的问题',
                              counterText: '',
                              isDense: true,
                              border: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(16),
                              ),
                            ),
                            textInputAction: TextInputAction.send,
                            onSubmitted: (_) => _send(),
                          ),
                        ),
                        const SizedBox(width: 8),
                        IconButton.filled(
                          tooltip: '发送',
                          onPressed: _loading ? null : () => _send(),
                          icon: const Icon(Icons.arrow_upward),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    ),
  );

  Widget _message(_Exchange message) => Padding(
    padding: const EdgeInsets.only(bottom: 22),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Align(
          alignment: Alignment.centerRight,
          child: Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: const Color(0xFFE2EFFF),
              borderRadius: BorderRadius.circular(18),
            ),
            child: Text(
              message.question,
              style: const TextStyle(fontSize: 16, height: 1.5),
            ),
          ),
        ),
        if (message.answer != null || message.error != null) ...[
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(18),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (message.verdict != null || message.insufficient) ...[
                  Text(
                    message.insufficient
                        ? '合同依据不足'
                        : _verdictLabel(message.verdict!),
                    style: const TextStyle(
                      fontWeight: FontWeight.bold,
                      color: Color(0xFF526580),
                    ),
                  ),
                  const SizedBox(height: 8),
                ],
                SelectableText(
                  message.error ?? message.answer ?? '',
                  style: const TextStyle(
                    fontSize: 16,
                    height: 1.6,
                    color: Color(0xFF253247),
                  ),
                ),
                for (final condition in message.conditions)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      '• $condition',
                      style: const TextStyle(height: 1.5),
                    ),
                  ),
                if (message.error != null)
                  TextButton.icon(
                    onPressed: _loading ? null : () => _request(message),
                    icon: const Icon(Icons.refresh),
                    label: const Text('重试这条问题'),
                  ),
                if (message.citations.isNotEmpty)
                  TextButton.icon(
                    onPressed: () => showPolicyEvidenceSheet(
                      context,
                      title: '这条回答的合同依据',
                      citations: message.citations,
                      onOpenCitation: (citation) =>
                          _openDocument(citation.pageStart),
                    ),
                    icon: const Icon(Icons.menu_book_outlined),
                    label: Text('查看合同依据（${message.citations.length}）'),
                  ),
              ],
            ),
          ),
        ],
      ],
    ),
  );
}
