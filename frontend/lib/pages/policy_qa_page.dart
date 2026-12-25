import 'dart:async';
import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

import '../models/policy_models.dart';
import '../models/policy_history.dart';
import '../models/policy_answer_presentation.dart';
import '../services/policy_api.dart';
import '../widgets/policy_answer_body.dart';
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

  factory _Exchange.fromHistory(PolicyHistoryEntry record) {
    final exchange = _Exchange(record.question, record.isClaim);
    exchange.historyId = record.id;
    exchange.createdAt = record.createdAt;
    final answer = record.answer;
    final claim = record.claimResult;
    if (answer != null) {
      exchange.answer = answer.answer;
      exchange.insufficient = answer.insufficientEvidence;
      exchange.citations = answer.citations;
    } else if (claim != null) {
      exchange.answer = claim.explanation;
      exchange.verdict = claim.verdict;
      exchange.conditions = claim.conditions;
      exchange.citations = claim.citations;
    }
    return exchange;
  }

  final String question;
  final bool isClaim;
  int? historyId;
  DateTime? createdAt;
  String? answer;
  String? error;
  String? verdict;
  bool insufficient = false;
  bool stoppedWaiting = false;
  List<String> conditions = [];
  List<PolicyCitation> citations = [];
}

class _PolicyQaPageState extends State<PolicyQaPage> {
  Color get _background => AppPalette.current.canvas;
  PolicyApi get _api => widget.api ?? PolicyApi.instance;
  final _controller = TextEditingController();
  final _scrollController = ScrollController();
  final List<_Exchange> _messages = [];
  bool _loading = false;
  bool _isClaim = false;
  bool _historyLoading = false;
  bool _historyLoaded = false;
  String? _historyError;
  int? _nextBeforeId;
  int _pageVersion = 0;
  bool _initialQuestionSent = false;
  Timer? _waitingTimer;
  int _waitingSeconds = 0;
  int _requestVersion = 0;
  _Exchange? _pendingExchange;

  bool get _canSend => _historyLoaded && !_historyLoading && !_loading;

  @override
  void initState() {
    super.initState();
    _resetHistory();
  }

  @override
  void didUpdateWidget(covariant PolicyQaPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.policyId != widget.policyId || oldWidget.api != widget.api) {
      _controller.clear();
      _resetHistory();
    }
  }

  void _resetHistory() {
    _waitingTimer?.cancel();
    _requestVersion++;
    _pendingExchange = null;
    final version = ++_pageVersion;
    _messages.clear();
    _loading = false;
    _isClaim = false;
    _historyLoading = false;
    _historyLoaded = false;
    _historyError = null;
    _nextBeforeId = null;
    _initialQuestionSent = false;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_isCurrent(version)) _loadHistory();
    });
  }

  bool _isCurrent(int version) => mounted && version == _pageVersion;

  Future<void> _loadHistory({bool older = false}) async {
    if (_historyLoading || _loading) return;
    if (older ? (!_historyLoaded || _nextBeforeId == null) : _historyLoaded) {
      return;
    }
    final version = _pageVersion;
    final cursor = older ? _nextBeforeId : null;
    var restored = false;
    setState(() {
      _historyLoading = true;
      _historyError = null;
    });
    try {
      final page = await _api.getHistory(widget.policyId, beforeId: cursor);
      if (!_isCurrent(version)) return;
      final previousOffset = _scrollController.hasClients
          ? _scrollController.offset
          : 0.0;
      final previousMax = _scrollController.hasClients
          ? _scrollController.position.maxScrollExtent
          : 0.0;
      final saved = <int, _Exchange>{
        for (final message in _messages)
          if (message.historyId != null) message.historyId!: message,
      };
      for (final record in page.items) {
        saved.putIfAbsent(record.id, () => _Exchange.fromHistory(record));
      }
      final ordered = saved.values.toList()
        ..sort((a, b) => a.historyId!.compareTo(b.historyId!));
      // Newly sent exchanges have no history ID in the existing POST response.
      // Older-page cursors stay anchored to the initial snapshot, so they
      // cannot fetch these new exchanges again or duplicate them on screen.
      final current = _messages
          .where((message) => message.historyId == null)
          .toList();
      setState(() {
        _messages
          ..clear()
          ..addAll(ordered)
          ..addAll(current);
        _nextBeforeId = page.nextBeforeId;
        _historyLoaded = true;
      });
      restored = true;
      if (older) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!_isCurrent(version) || !_scrollController.hasClients) return;
          final max = _scrollController.position.maxScrollExtent;
          _scrollController.jumpTo(
            (previousOffset + max - previousMax).clamp(0.0, max).toDouble(),
          );
        });
      } else {
        _scrollToBottom();
      }
    } catch (error) {
      if (!_isCurrent(version)) return;
      setState(() {
        _historyError = error is PolicyApiException
            ? (error.statusCode == 404
                  ? '暂时无法读取这份保单的历史记录，请确认保单仍可访问后重试。'
                  : error.userMessage)
            : '历史记录加载失败，请稍后重试';
      });
    } finally {
      if (_isCurrent(version)) setState(() => _historyLoading = false);
    }
    if (!_isCurrent(version) || !restored || older || _initialQuestionSent) {
      return;
    }
    _initialQuestionSent = true;
    final initial = widget.initialQuestion?.trim();
    if (initial != null && initial.isNotEmpty) await _send(initial);
  }

  @override
  void dispose() {
    _waitingTimer?.cancel();
    _controller.dispose();
    _scrollController.dispose();
    super.dispose();
  }

  Future<void> _send([String? quickQuestion]) async {
    final question = (quickQuestion ?? _controller.text).trim();
    if (!_canSend || question.isEmpty) return;
    if (question.length > (_isClaim ? 500 : 2000)) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(_isClaim ? '请将需要核对的说法控制在 500 字以内' : '请将问题控制在 2000 字以内'),
        ),
      );
      return;
    }
    final exchange = _Exchange(question, _isClaim);
    if (quickQuestion == null) _controller.clear();
    FocusScope.of(context).unfocus();
    setState(() => _messages.add(exchange));
    await _request(exchange);
  }

  Future<void> _request(_Exchange exchange) async {
    if (!_canSend) return;
    final version = _pageVersion;
    final policyId = widget.policyId;
    final requestVersion = ++_requestVersion;
    bool isCurrentRequest() =>
        _isCurrent(version) && requestVersion == _requestVersion;
    setState(() {
      _loading = true;
      exchange.error = null;
      exchange.stoppedWaiting = false;
      _pendingExchange = exchange;
      _waitingSeconds = 0;
    });
    _waitingTimer?.cancel();
    _waitingTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (isCurrentRequest()) setState(() => _waitingSeconds++);
    });
    _scrollToBottom();
    try {
      if (exchange.isClaim) {
        final result = await _api.verifyClaim(policyId, exchange.question);
        if (!isCurrentRequest()) return;
        setState(() {
          exchange.answer = result.explanation;
          exchange.verdict = result.verdict;
          exchange.conditions = result.conditions;
          exchange.citations = result.citations;
        });
      } else {
        final result = await _api.ask(policyId, exchange.question);
        if (!isCurrentRequest()) return;
        setState(() {
          exchange.answer = result.answer;
          exchange.insufficient = result.insufficientEvidence;
          exchange.citations = result.citations;
        });
      }
    } catch (error) {
      if (!isCurrentRequest()) return;
      setState(
        () => exchange.error = error is PolicyApiException
            ? error.userMessage
            : '暂时未能取得回答，请重试',
      );
    } finally {
      if (isCurrentRequest()) {
        _waitingTimer?.cancel();
        setState(() {
          _loading = false;
          _pendingExchange = null;
        });
        _scrollToBottom();
      }
    }
  }

  void _stopWaiting() {
    final exchange = _pendingExchange;
    if (!_loading || exchange == null) return;
    _requestVersion++;
    _waitingTimer?.cancel();
    setState(() {
      exchange.stoppedWaiting = true;
      exchange.error = '已停止等待。后台可能仍在处理，可稍后重新进入查看历史记录。';
      _loading = false;
      _pendingExchange = null;
    });
    _scrollToBottom();
  }

  void _scrollToBottom() {
    final version = _pageVersion;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_isCurrent(version) || !_scrollController.hasClients) return;
      _scrollController.animateTo(
        _scrollController.position.maxScrollExtent,
        duration: const Duration(milliseconds: 200),
        curve: Curves.easeOut,
      );
    });
  }

  void _openDocument([int? page, bool originalLayout = false]) =>
      Navigator.push(
        context,
        MaterialPageRoute(
          builder: (_) => PolicyDocumentPage(
            policyId: widget.policyId,
            initialPage: page,
            preferOriginalLayout: originalLayout,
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
          leadingWidth: 56,
          centerTitle: true,
          leading: IconButton(
            tooltip: '返回',
            onPressed: () => Navigator.pop(context),
            icon: const Icon(Icons.arrow_back_ios_new_rounded, size: 21),
          ),
          title: const Text(
            '问这份保单',
            style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600),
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
                  padding: const EdgeInsets.fromLTRB(18, 12, 18, 20),
                  children: [
                    _historyHeader(),
                    if (_historyLoaded && _messages.isEmpty) ...[
                      Text(
                        '根据当前合同回答，并提供可核对的依据。',
                        style: TextStyle(
                          color: AppPalette.current.muted,
                          height: 1.6,
                        ),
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
                            onPressed: _canSend ? () => _send(question) : null,
                            child: Text(question),
                          ),
                        ),
                    ],
                    for (final message in _messages) _message(message),
                  ],
                ),
              ),
              Container(
                color: _background,
                padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    if (_loading)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 8),
                        child: Row(
                          children: [
                            const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            ),
                            const SizedBox(width: 10),
                            Expanded(
                              child: Text(
                                '正在核对依据并生成回答 · $_waitingSeconds 秒'
                                '${_waitingSeconds >= 10 ? '\n首次提问可能较慢，可停止等待。' : ''}',
                                style: const TextStyle(
                                  fontSize: 13,
                                  height: 1.5,
                                ),
                              ),
                            ),
                            TextButton(
                              onPressed: _stopWaiting,
                              child: const Text('停止等待'),
                            ),
                          ],
                        ),
                      ),
                    ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 300),
                      child: SegmentedButton<bool>(
                        expandedInsets: EdgeInsets.zero,
                        showSelectedIcon:
                            MediaQuery.textScalerOf(context).scale(14) <= 21,
                        style: ButtonStyle(
                          visualDensity: VisualDensity.compact,
                          padding: const WidgetStatePropertyAll(
                            EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                          ),
                          iconSize: const WidgetStatePropertyAll(18),
                          minimumSize: const WidgetStatePropertyAll(
                            Size(0, 38),
                          ),
                          side: const WidgetStatePropertyAll(BorderSide.none),
                          textStyle: const WidgetStatePropertyAll(
                            TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                          backgroundColor: WidgetStateProperty.resolveWith(
                            (states) => states.contains(WidgetState.selected)
                                ? AppPalette.current.soft
                                : AppPalette.current.surface,
                          ),
                        ),
                        segments: const [
                          ButtonSegment(
                            value: false,
                            label: Text('合同问答', maxLines: 1, softWrap: false),
                          ),
                          ButtonSegment(
                            value: true,
                            label: Text('核对说法', maxLines: 1, softWrap: false),
                          ),
                        ],
                        selected: {_isClaim},
                        onSelectionChanged: !_canSend
                            ? null
                            : (selection) =>
                                  setState(() => _isClaim = selection.first),
                      ),
                    ),
                    const SizedBox(height: 12),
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
                              filled: true,
                              fillColor: AppPalette.current.surface,
                              contentPadding: const EdgeInsets.symmetric(
                                horizontal: 16,
                                vertical: 14,
                              ),
                              border: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(26),
                              ),
                              enabledBorder: OutlineInputBorder(
                                borderRadius: BorderRadius.circular(26),
                                borderSide: BorderSide(
                                  color: AppPalette.current.stroke,
                                ),
                              ),
                            ),
                            textInputAction: TextInputAction.send,
                            onSubmitted: (_) => _send(),
                          ),
                        ),
                        const SizedBox(width: 8),
                        ValueListenableBuilder<TextEditingValue>(
                          valueListenable: _controller,
                          builder: (context, value, child) => IconButton.filled(
                            style: IconButton.styleFrom(
                              minimumSize: const Size(46, 46),
                            ),
                            tooltip: '发送',
                            onPressed: _canSend && value.text.trim().isNotEmpty
                                ? () => _send()
                                : null,
                            icon: const Icon(Icons.arrow_upward),
                          ),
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

  Widget _historyHeader() {
    if (_historyLoading || (!_historyLoaded && _historyError == null)) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 16),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const SizedBox(
              width: 18,
              height: 18,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
            const SizedBox(width: 10),
            Text(_historyLoaded ? '正在加载更早记录…' : '正在恢复历史记录…'),
          ],
        ),
      );
    }
    if (_historyError != null) {
      return Padding(
        padding: const EdgeInsets.only(bottom: 16),
        child: Column(
          children: [
            Text(
              _historyError!,
              textAlign: TextAlign.center,
              style: TextStyle(color: AppPalette.current.muted, height: 1.5),
            ),
            TextButton.icon(
              onPressed: _loading
                  ? null
                  : () => _loadHistory(older: _historyLoaded),
              icon: const Icon(Icons.refresh),
              label: const Text('重新加载历史记录'),
            ),
          ],
        ),
      );
    }
    if (_nextBeforeId != null) {
      return Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: Center(
          child: TextButton(
            onPressed: _loading ? null : () => _loadHistory(older: true),
            child: const Text('加载更早记录'),
          ),
        ),
      );
    }
    return const SizedBox.shrink();
  }

  String _timeLabel(DateTime value) {
    final local = value.toLocal();
    String two(int number) => number.toString().padLeft(2, '0');
    return '${local.year}-${two(local.month)}-${two(local.day)} '
        '${two(local.hour)}:${two(local.minute)}';
  }

  void _showAnswerEvidence(
    PolicyAnswerPresentation presentation, [
    String? evidenceId,
  ]) {
    showPolicyEvidenceSheet(
      context,
      title: '合同依据',
      citations: presentation.citations.values.toList(),
      policyId: widget.policyId,
      api: _api,
      relatedAnswers: presentation.relatedAnswers,
      initialEvidenceId: evidenceId,
      isAnswer: true,
      onOpenCitation: (citation) => _openDocument(
        citation.navigationPage > 0 ? citation.navigationPage : null,
        citation.preferOriginalLayout,
      ),
    );
  }

  Widget _message(_Exchange message) {
    final presentation = PolicyAnswerPresentation(
      message.error ?? message.answer ?? '',
      message.citations,
    );
    return Padding(
      key: message.historyId == null
          ? ObjectKey(message)
          : ValueKey('history-${message.historyId}'),
      padding: const EdgeInsets.only(bottom: 22),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (message.createdAt != null || message.isClaim)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                [
                  message.isClaim ? '核对说法' : '合同问答',
                  if (message.createdAt != null) _timeLabel(message.createdAt!),
                ].join(' · '),
                textAlign: TextAlign.right,
                style: TextStyle(fontSize: 12, color: AppPalette.current.muted),
              ),
            ),
          Align(
            alignment: Alignment.centerRight,
            child: Container(
              constraints: const BoxConstraints(maxWidth: 352),
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
              decoration: BoxDecoration(
                color: AppPalette.current.soft,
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
              padding: const EdgeInsets.fromLTRB(20, 18, 20, 8),
              decoration: BoxDecoration(
                color: AppPalette.current.surface,
                borderRadius: BorderRadius.circular(22),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: .018),
                    blurRadius: 20,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (message.answer != null && message.error == null) ...[
                    Row(
                      children: [
                        Icon(
                          Icons.menu_book_outlined,
                          size: 17,
                          color: AppPalette.current.muted,
                        ),
                        const SizedBox(width: 8),
                        Text(
                          message.insufficient && message.citations.isEmpty
                              ? '合同依据待核对'
                              : '根据当前合同整理',
                          style: TextStyle(
                            fontSize: 12,
                            height: 1.5,
                            color: AppPalette.current.muted,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 18),
                  ],
                  if (message.verdict != null || message.insufficient) ...[
                    Text(
                      message.insufficient
                          ? (message.citations.isEmpty ? '合同依据不足' : '部分信息仍无法确定')
                          : _verdictLabel(message.verdict!),
                      style: TextStyle(
                        fontWeight: FontWeight.bold,
                        color: AppPalette.current.muted,
                      ),
                    ),
                    const SizedBox(height: 8),
                  ],
                  PolicyAnswerBody(
                    presentation: presentation,
                    onOpenEvidence: (id) =>
                        _showAnswerEvidence(presentation, id),
                  ),
                  for (final condition in message.conditions)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: PolicyAnswerBody(
                        presentation: PolicyAnswerPresentation(
                          '• $condition',
                          message.citations,
                        ),
                        onOpenEvidence: (id) =>
                            _showAnswerEvidence(presentation, id),
                      ),
                    ),
                  if (presentation.missingIds.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 12, bottom: 8),
                      child: Text(
                        '部分引用未返回来源，暂时无法定位，请查看合同原文核对。',
                        style: TextStyle(
                          fontSize: 12,
                          height: 1.6,
                          color: AppPalette.current.muted,
                        ),
                      ),
                    ),
                  if (message.error != null && !message.stoppedWaiting)
                    TextButton.icon(
                      onPressed: _canSend ? () => _request(message) : null,
                      icon: const Icon(Icons.refresh),
                      label: const Text('重试这条问题'),
                    ),
                  if (presentation.citations.isNotEmpty) ...[
                    const SizedBox(height: 18),
                    Divider(
                      height: 1,
                      color: AppPalette.current.stroke.withValues(alpha: .5),
                    ),
                    TextButton(
                      onPressed: () => _showAnswerEvidence(presentation),
                      style: TextButton.styleFrom(
                        padding: const EdgeInsets.symmetric(vertical: 13),
                        foregroundColor: AppPalette.current.ink,
                      ),
                      child: Row(
                        children: [
                          const Icon(Icons.menu_book_outlined, size: 19),
                          const SizedBox(width: 10),
                          const Expanded(
                            child: Text(
                              '查看合同依据',
                              style: TextStyle(
                                fontSize: 14,
                                fontWeight: FontWeight.w400,
                              ),
                            ),
                          ),
                          Text(
                            '${presentation.citations.length}条',
                            style: TextStyle(
                              fontSize: 13,
                              color: AppPalette.current.muted,
                            ),
                          ),
                          const SizedBox(width: 7),
                          const Icon(Icons.chevron_right, size: 19),
                        ],
                      ),
                    ),
                  ] else
                    const SizedBox(height: 12),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}
