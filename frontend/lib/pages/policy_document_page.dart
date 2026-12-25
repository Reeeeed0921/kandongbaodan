import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../services/pdf_window_stub.dart'
    if (dart.library.js_interop) '../services/pdf_window_web.dart'
    as pdf_window;
import '../widgets/glass_back_button.dart';
import '../widgets/policy_original_page_view.dart';
import '../widgets/policy_source_blocks.dart';

class PolicyDocumentPage extends StatefulWidget {
  const PolicyDocumentPage({
    super.key,
    required this.policyId,
    this.initialPage,
    this.api,
    this.preferOriginalLayout = false,
  });
  final String policyId;
  final int? initialPage;
  final PolicyApi? api;
  final bool preferOriginalLayout;

  @override
  State<PolicyDocumentPage> createState() => _PolicyDocumentPageState();
}

class _PolicyDocumentPageState extends State<PolicyDocumentPage> {
  SourceDocument? _source;
  String? _error;
  bool _loading = true;
  int _index = 0;
  late bool _originalLayout;
  PolicyApi get _api => widget.api ?? PolicyApi.instance;

  @override
  void initState() {
    super.initState();
    // Extract prose by default; table blocks retain native row/column layout.
    _originalLayout = false;
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final source = await _api.getDocumentText(widget.policyId);
      if (!mounted) return;
      final found = source.pages.indexWhere(
        (page) => page.pageNumber == widget.initialPage,
      );
      setState(() {
        _source = source;
        _index = found < 0 ? 0 : found;
      });
    } on PolicyApiException catch (error) {
      if (mounted) setState(() => _error = error.userMessage);
    } catch (_) {
      if (mounted) setState(() => _error = '暂时无法加载合同原文');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _openPdf() async {
    final page = _source != null && _source!.pages.isNotEmpty
        ? _source!.pages[_index].pageNumber
        : widget.initialPage ?? 1;
    final window = pdf_window.PdfWindow();
    if (!window.opened) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('无法打开 PDF，请允许浏览器弹出窗口后重试')));
      }
      return;
    }
    try {
      final bytes = await _api.getDocumentBytes(widget.policyId);
      window.show(bytes, page);
    } catch (_) {
      window.close();
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('无法打开 PDF，请稍后重试')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final pages = _source?.pages ?? const <SourcePage>[];
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: AppPalette.current.canvas,
          appBar: AppBar(
            title: const Text('合同原文', style: TextStyle(fontSize: 20)),
            leadingWidth: 72,
            leading: Padding(
              padding: const EdgeInsets.only(left: 12),
              child: Center(
                child: GlassBackButton(onPressed: () => Navigator.pop(context)),
              ),
            ),
            actions: [
              IconButton(
                tooltip: '打开原始 PDF',
                onPressed: _openPdf,
                icon: const Icon(Icons.open_in_new),
              ),
            ],
          ),
          body: _loading
              ? const Center(child: CircularProgressIndicator())
              : _error != null
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(_error!),
                        const SizedBox(height: 16),
                        FilledButton(onPressed: _load, child: const Text('重试')),
                        TextButton(
                          onPressed: _openPdf,
                          child: const Text('直接打开 PDF'),
                        ),
                      ],
                    ),
                  ),
                )
              : pages.isEmpty
              ? const Center(child: Text('尚无可展示的识别文字'))
              : Column(
                  children: [
                    Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 16,
                        vertical: 8,
                      ),
                      child: Row(
                        children: [
                          IconButton(
                            tooltip: '上一页',
                            onPressed: _index > 0
                                ? () => setState(() => _index--)
                                : null,
                            icon: const Icon(Icons.chevron_left),
                          ),
                          Expanded(
                            child: DropdownButton<int>(
                              isExpanded: true,
                              value: _index,
                              items: [
                                for (var i = 0; i < pages.length; i++)
                                  DropdownMenuItem(
                                    value: i,
                                    child: Text(
                                      '第 ${pages[i].pageNumber} 页 / ${_source!.pageCount} 页',
                                    ),
                                  ),
                              ],
                              onChanged: (value) {
                                if (value != null) {
                                  setState(() => _index = value);
                                }
                              },
                            ),
                          ),
                          IconButton(
                            tooltip: '下一页',
                            onPressed: _index < pages.length - 1
                                ? () => setState(() => _index++)
                                : null,
                            icon: const Icon(Icons.chevron_right),
                          ),
                        ],
                      ),
                    ),
                    if (pages.isNotEmpty)
                      Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          TextButton(
                            onPressed: () =>
                                setState(() => _originalLayout = true),
                            child: Text(
                              '原版页面',
                              style: TextStyle(
                                fontWeight: _originalLayout
                                    ? FontWeight.bold
                                    : FontWeight.normal,
                              ),
                            ),
                          ),
                          TextButton(
                            onPressed: () =>
                                setState(() => _originalLayout = false),
                            child: Text(
                              '提取原文',
                              style: TextStyle(
                                fontWeight: !_originalLayout
                                    ? FontWeight.bold
                                    : FontWeight.normal,
                              ),
                            ),
                          ),
                        ],
                      ),
                    Padding(
                      padding: EdgeInsets.symmetric(horizontal: 20),
                      child: Text(
                        _originalLayout
                            ? '原始PDF页面，可放大拖动查看。'
                            : pages[_index].layoutKind == 'blank'
                            ? '本页为空白页，保留原始页码。'
                            : '正文可选择复制，表格按原始行列展示。',
                        style: TextStyle(fontSize: 12, color: Colors.black54),
                      ),
                    ),
                    Expanded(
                      child: _originalLayout
                          ? PolicyOriginalPageView(
                              api: _api,
                              policyId: widget.policyId,
                              page: pages[_index].pageNumber,
                              onOpenPdf: _openPdf,
                              focusVisual: false,
                            )
                          : SingleChildScrollView(
                              key: ValueKey(_index),
                              padding: const EdgeInsets.all(20),
                              child: PolicySourceBlocks(
                                blocks: pages[_index].displayBlocks,
                                fallbackText: pages[_index].text.isEmpty
                                    ? (pages[_index].layoutKind == 'blank'
                                          ? '空白页'
                                          : '本页未识别出文字，请打开原始PDF核对。')
                                    : pages[_index].text,
                                policyId: widget.policyId,
                                api: _api,
                                showOriginalAction: false,
                                fontSize: 16,
                              ),
                            ),
                    ),
                  ],
                ),
        ),
      ),
    );
  }
}
