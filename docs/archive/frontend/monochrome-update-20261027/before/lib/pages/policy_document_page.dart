import 'package:flutter/material.dart';

import '../models/policy_models.dart';
import '../services/policy_api.dart';
import '../services/pdf_window_stub.dart'
    if (dart.library.js_interop) '../services/pdf_window_web.dart'
    as pdf_window;
import '../widgets/glass_back_button.dart';

class PolicyDocumentPage extends StatefulWidget {
  const PolicyDocumentPage({
    super.key,
    required this.policyId,
    this.initialPage,
    this.api,
  });
  final String policyId;
  final int? initialPage;
  final PolicyApi? api;

  @override
  State<PolicyDocumentPage> createState() => _PolicyDocumentPageState();
}

class _PolicyDocumentPageState extends State<PolicyDocumentPage> {
  SourceDocument? _source;
  String? _error;
  bool _loading = true;
  int _index = 0;
  PolicyApi get _api => widget.api ?? PolicyApi.instance;

  @override
  void initState() {
    super.initState();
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
          backgroundColor: const Color(0xFFF6F8FB),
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
                    const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 20),
                      child: Text(
                        '以下为识别文字；排版、表格和签章请核对原始 PDF。',
                        style: TextStyle(fontSize: 12, color: Colors.black54),
                      ),
                    ),
                    Expanded(
                      child: SingleChildScrollView(
                        key: ValueKey(_index),
                        padding: const EdgeInsets.all(20),
                        child: SelectableText(
                          pages[_index].text.isEmpty
                              ? '本页未识别出文字，请查看原始 PDF。'
                              : pages[_index].text,
                          style: const TextStyle(fontSize: 16, height: 1.8),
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
