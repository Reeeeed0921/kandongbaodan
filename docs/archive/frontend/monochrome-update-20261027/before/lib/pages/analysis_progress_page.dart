import 'package:flutter/material.dart';
import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../widgets/glass_back_button.dart';
import 'policy_document_page.dart';
import 'policy_overview_page.dart';
import 'policy_qa_page.dart';
class AnalysisProgressPage extends StatefulWidget {
  const AnalysisProgressPage({
    super.key,
    this.attachments = const [],
    this.existingPolicy,
    this.initialQuestion,
    this.api,
    this.onUploaded,
    this.pollInterval = const Duration(seconds: 2),
  }) : assert(attachments.length > 0 || existingPolicy != null);
  final List<UploadAttachment> attachments;
  final PolicyRecord? existingPolicy;
  final String? initialQuestion;
  final PolicyApi? api;
  final VoidCallback? onUploaded;
  final Duration pollInterval;
  @override
  State<AnalysisProgressPage> createState() => _AnalysisProgressPageState();
}
class _AnalysisProgressPageState extends State<AnalysisProgressPage> {
  static const _ink = Color(0xFF19191B);
  static const _muted = Color(0xFF8E8E93);
  static const _soft = Color(0xFFF0F0F2);
  static const _stroke = Color(0xFFE9E9ED);
  PolicyRecord? _policy;
  PolicyStatus? _status;
  PolicySummary? _summary;
  SourceDocument? _source;
  String? _error;
  bool _busy = true;
  bool _summarizing = false;
  int _runId = 0;
  int _tab = 0;
  PolicyApi get _api => widget.api ?? PolicyApi.instance;
  @override
  void initState() {
    super.initState();
    _policy = widget.existingPolicy;
    _run();
  }
  @override
  void dispose() {
    _runId++;
    super.dispose();
  }
  Future<void> _run({bool retryIngestion = false}) async {
    final run = ++_runId;
    bool active() => mounted && run == _runId;
    setState(() {
      _busy = true;
      _error = null;
      _summarizing = false;
    });
    try {
      if (_policy == null) {
        final policy = await _api.uploadFiles(widget.attachments);
        // The upload callback also clears attachments on the home page if this
        // view was closed while the server was finishing the upload.
        widget.onUploaded?.call();
        if (!active()) return;
        setState(() => _policy = policy);
      }
      final id = _policy!.policyId;
      if (retryIngestion) await _api.retry(id);
      if (!active()) return;
      final deadline = DateTime.now().add(const Duration(minutes: 10));
      var startedPending = retryIngestion;
      while (active()) {
        final status = await _api.getStatus(id);
        if (!active()) return;
        setState(() => _status = status);
        if (status.isFailed) {
          throw const PolicyApiException('保单处理失败。请检查文件是否清晰、完整，然后重试。');
        }
        if (status.isReady) break;
        if (status.status == 'uploaded' && !startedPending) {
          startedPending = true;
          try {
            await _api.retry(id);
          } on PolicyApiException catch (error) {
            if (error.statusCode != 409) rethrow;
          }
        }
        if (DateTime.now().isAfter(deadline)) {
          throw const PolicyApiException('处理时间较长。可以稍后从“我的保单”继续查看，任务仍会在后台运行。');
        }
        await Future<void>.delayed(widget.pollInterval);
      }
      if (!active()) return;
      setState(() => _summarizing = true);
      // Summary readiness is distinct from document readiness: even if summary
      // generation fails, the already indexed policy can still answer questions.
      try {
        final source = await _api.getDocumentText(id);
        if (active()) setState(() => _source = source);
      } catch (_) {
        // Source text can be retried independently on the document page.
      }
      if (!active()) return;
      final summary = await _api.getSummary(id);
      if (!active()) return;
      setState(() => _summary = summary);
    } on PolicyApiException catch (error) {
      if (active()) setState(() => _error = error.userMessage);
    } catch (_) {
      if (active()) setState(() => _error = '暂时无法完成处理，请稍后重试');
    } finally {
      if (active()) {
        setState(() {
          _busy = false;
          _summarizing = false;
        });
      }
    }
  }
  String get _currentLabel {
    if (_summary != null) return '保单分析已完成';
    if (_error != null) return '暂时未能完成分析';
    if (_policy == null) return '正在上传并整理附件';
    if (_summarizing) return '正在整理保单摘要';
    return switch (_status?.stage) {
      'parse' => '正在识别合同文字',
      'chunk' => '正在整理合同条款',
      'index' => '正在建立条款检索',
      _ => '正在等待处理结果',
    };
  }
  int get _stage {
    if (_summary != null) return 4;
    if (_summarizing || _status?.isReady == true) return 3;
    return switch (_status?.stage) {
      'index' => 2,
      'chunk' => 1,
      _ => 0,
    };
  }
  void _openOverview() {
    Navigator.pushReplacement(
      context,
      MaterialPageRoute(
        builder: (_) => PolicyOverviewPage(
          policyId: _policy!.policyId,
          initialSummary: _summary,
          initialQuestion: widget.initialQuestion,
          api: _api,
        ),
      ),
    );
  }
  // Fast preview deliberately distinguishes extracted source text from AI summary.
  // The existing summary API currently resolves after ingestion is ready.
  Widget _buildQuickPreview() {
    final hasSummary = _summary != null;
    final excerpt = _source == null
        ? ''
        : _source!.pages
            .map((page) => page.text.trim())
            .where((text) => text.isNotEmpty)
            .take(1)
            .join(' ');
    final hasExcerpt = excerpt.isNotEmpty;
    final waiting = _busy && !hasSummary && !hasExcerpt;
    return AnimatedSize(
      duration: const Duration(milliseconds: 380),
      curve: Curves.easeInOutCubic,
      alignment: Alignment.topCenter,
      child: Container(
        key: const ValueKey('preview-card'),
        padding: const EdgeInsets.all(20),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(24),
          border: Border.all(color: const Color(0xFFE9E9ED)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.auto_awesome_outlined, color: _ink, size: 21),
                const SizedBox(width: 9),
                const Expanded(
                  child: Text('快速预览',
                      style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                  decoration: BoxDecoration(
                    color: const Color(0xFFF0F0F2),
                    borderRadius: BorderRadius.circular(20),
                  ),
                  child: Text(
                    hasSummary ? '摘要已生成' : hasExcerpt ? '原文预览' : '等待生成',
                    style: const TextStyle(
                      fontSize: 11, fontWeight: FontWeight.w600, color: _ink),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            const Text(
              '先查看已返回的信息；完整结论请以最终分析报告为准。',
              style: TextStyle(fontSize: 12, color: Colors.black54, height: 1.5),
            ),
            const SizedBox(height: 16),
            AnimatedSwitcher(
              duration: const Duration(milliseconds: 360),
              switchInCurve: Curves.easeOutCubic,
              switchOutCurve: Curves.easeInCubic,
              child: hasSummary
                  ? Column(
                      key: const ValueKey('summary-ready'),
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Row(children: [
                          Icon(Icons.check_circle_outline, color: Color(0xFF242426), size: 18),
                          SizedBox(width: 8),
                          Expanded(child: Text('完整摘要已经生成，可以查看保单总览。')),
                        ]),
                        const SizedBox(height: 12),
                        SizedBox(
                          width: double.infinity,
                          child: OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: _ink,
                    side: const BorderSide(color: _stroke),
                    shape: const StadiumBorder(),
                  ),
                            onPressed: _openOverview,
                            icon: const Icon(Icons.arrow_forward, size: 18),
                            label: const Text('查看完整摘要'),
                          ),
                        ),
                      ],
                    )
                  : hasExcerpt
                      ? Column(
                          key: const ValueKey('source-excerpt'),
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('已识别的原文片段',
                                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                            const SizedBox(height: 8),
                            Text(
                              excerpt,
                              maxLines: 5,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                  fontSize: 13, color: Color(0xFF66666D), height: 1.65),
                            ),
                            const SizedBox(height: 8),
                            const Text('此处是原文节选，并非 AI 摘要。',
                                style: TextStyle(fontSize: 11, color: Colors.black45)),
                          ],
                        )
                      : Column(
                          key: const ValueKey('preview-loading'),
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            for (final width in [double.infinity, 245.0, 180.0])
                              Padding(
                                padding: const EdgeInsets.only(bottom: 11),
                                child: Container(
                                  width: width,
                                  height: 11,
                                  decoration: BoxDecoration(
                                    color: const Color(0xFFEDEDF0),
                                    borderRadius: BorderRadius.circular(8),
                                  ),
                                ),
                              ),
                            Text(
                              _error != null
                                  ? '暂时没有可预览的内容。可在下方查看失败原因并重试。'
                                  : waiting
                                      ? '正在获取可预览的信息…'
                                      : '预览暂不可用，完整分析仍可继续。',
                              style: const TextStyle(fontSize: 12, color: Colors.black54),
                            ),
                          ],
                        ),
            ),
          ],
        ),
      ),
    );
  }
  @override
  Widget build(BuildContext context) {
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: const Color(0xFFF8F8FA),
          appBar: AppBar(
            backgroundColor: const Color(0xFFF8F8FA),
            surfaceTintColor: Colors.transparent,
            leadingWidth: 72,
            leading: Padding(
              padding: const EdgeInsets.only(left: 12),
              child: Center(
                child: GlassBackButton(onPressed: () => Navigator.pop(context)),
              ),
            ),
            title: const Text(
              '保单智能分析',
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.w800, color: _ink),
            ),
          ),
          body: ListView(
            padding: const EdgeInsets.all(20),
            children: [
              _buildQuickPreview(),
              const SizedBox(height: 24),
              const Padding(
                padding: EdgeInsets.only(left: 2, bottom: 12),
                child: Text('分析进度',
                    style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800)),
              ),
              Container(
                padding: const EdgeInsets.all(20),
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(22),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Icon(
                          _summary != null
                              ? Icons.check_circle_rounded
                              : _error != null
                              ? Icons.info_outline
                              : Icons.auto_awesome_outlined,
                          color: _ink,
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            _currentLabel,
                            style: const TextStyle(
                              fontSize: 18,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    if (_policy != null)
                      Text(
                        _policy!.originalFilename,
                        style: const TextStyle(color: Colors.black54),
                      ),
                    const SizedBox(height: 20),
                    if (_busy)
                    const ClipRRect(
                      borderRadius: BorderRadius.all(Radius.circular(8)),
                      child: LinearProgressIndicator(
                        minHeight: 4,
                        color: _ink,
                        backgroundColor: _soft,
                      ),
                    ),
                    const SizedBox(height: 16),
                    for (var i = 0; i < 4; i++)
                      Padding(
                        padding: const EdgeInsets.symmetric(vertical: 8),
                        child: Row(
                          children: [
                            Icon(
                              _stage > i
                                  ? Icons.check_circle
                                  : _stage == i && _busy
                                  ? Icons.radio_button_checked
                                  : Icons.radio_button_unchecked,
                              color: _stage >= i ? _ink : _muted.withValues(alpha: .45),
                              size: 20,
                            ),
                            const SizedBox(width: 12),
                            Text(const ['识别原文', '整理条款', '建立检索', '生成摘要'][i]),
                          ],
                        ),
                      ),
                    const SizedBox(height: 12),
                    const Text(
                      '进度来自实际处理状态。上传完成后，返回首页也可以在“我的保单”继续查看。',
                      style: TextStyle(
                        fontSize: 13,
                        color: Colors.black54,
                        height: 1.5,
                      ),
                    ),
                  ],
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 18),
                Text(
                  _error!,
                  style: const TextStyle(color: Color(0xFF8F4540), height: 1.6),
                ),
                const SizedBox(height: 12),
                FilledButton.icon(
                  style: FilledButton.styleFrom(
                    backgroundColor: _ink,
                    foregroundColor: Colors.white,
                    shape: const StadiumBorder(),
                    minimumSize: const Size.fromHeight(46),
                  ),
                  onPressed: _busy
                      ? null
                      : () => _run(retryIngestion: _status?.isFailed == true),
                  icon: const Icon(Icons.refresh),
                  label: Text(_status?.isReady == true ? '重新生成摘要' : '重试'),
                ),
              ],
              const SizedBox(height: 20),
              if (_summary != null)
                FilledButton.icon(
                  style: FilledButton.styleFrom(
                    backgroundColor: _ink,
                    foregroundColor: Colors.white,
                    shape: const StadiumBorder(),
                    minimumSize: const Size.fromHeight(46),
                  ),
                  onPressed: _openOverview,
                  icon: const Icon(Icons.arrow_forward),
                  label: const Text('查看保单总览'),
                ),
              if (_status?.isReady == true) ...[
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: _ink,
                    side: const BorderSide(color: _stroke),
                    shape: const StadiumBorder(),
                  ),
                  onPressed: () => Navigator.push(
                    context,
                    MaterialPageRoute(
                      builder: (_) => PolicyQaPage(
                        policyId: _policy!.policyId,
                        initialQuestion: widget.initialQuestion,
                        api: _api,
                      ),
                    ),
                  ),
                  icon: const Icon(Icons.chat_bubble_outline),
                  label: const Text('直接问这份保单'),
                ),
              ],
              const SizedBox(height: 22),
              SegmentedButton<int>(
                style: ButtonStyle(
                  foregroundColor: WidgetStateProperty.resolveWith((states) =>
                    states.contains(WidgetState.selected) ? _ink : _muted),
                  backgroundColor: WidgetStateProperty.resolveWith((states) =>
                    states.contains(WidgetState.selected) ? _soft : Colors.white),
                  side: const WidgetStatePropertyAll(BorderSide(color: _stroke)),
                ),
                segments: const [
                  ButtonSegment(value: 0, label: Text('处理说明')),
                  ButtonSegment(value: 1, label: Text('识别原文')),
                ],
                selected: {_tab},
                onSelectionChanged: (value) =>
                    setState(() => _tab = value.first),
              ),
              const SizedBox(height: 16),
              if (_tab == 0)
                const Text(
                  '系统先读取 PDF 或识别照片中的文字，再整理条款并生成摘要。扫描件处理时间可能更长；摘要生成失败时，已完成解析的保单仍可提问。',
                  style: TextStyle(height: 1.7, color: Colors.black54),
                )
              else if (_source == null)
                const Text(
                  '文字识别完成后可在这里查看合同原文。',
                  style: TextStyle(color: Colors.black54),
                )
              else ...[
                for (final page in _source!.pages.take(3))
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            '第 ${page.pageNumber} 页',
                            style: const TextStyle(fontWeight: FontWeight.bold),
                          ),
                          const SizedBox(height: 8),
                          Text(
                            page.text.isEmpty ? '本页未识别出文字' : page.text,
                            maxLines: 8,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(height: 1.6),
                          ),
                        ],
                      ),
                    ),
                  ),
                TextButton(
                  onPressed: () => Navigator.push(
                    context,
                    MaterialPageRoute(
                      builder: (_) => PolicyDocumentPage(
                        policyId: _policy!.policyId,
                        api: _api,
                      ),
                    ),
                  ),
                  child: Text('查看完整合同（${_source!.pageCount} 页）'),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
