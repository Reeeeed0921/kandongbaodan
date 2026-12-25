import 'dart:typed_data';
import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../services/policy_api.dart';
import '../pages/policy_document_page.dart';

/// The same original pixels are used inline and in the enlarged viewer.
class PolicyChartCard extends StatefulWidget {
  const PolicyChartCard({
    super.key,
    required this.policyId,
    required this.api,
    required this.title,
    required this.pages,
    this.isSourcePage = false,
    this.tableIndex,
    this.showOriginalAction = true,
  });
  final String policyId;
  final PolicyApi api;
  final String title;
  final List<int> pages;
  final bool isSourcePage;
  final int? tableIndex;
  final bool showOriginalAction;
  @override
  State<PolicyChartCard> createState() => _PolicyChartCardState();
}

class _PolicyChartCardState extends State<PolicyChartCard> {
  final _images = <int, Future<Uint8List>>{};
  int _index = 0;
  Future<Uint8List> _image(int page) => _images.putIfAbsent(
    page,
    () => widget.api.getDocumentPageImage(
      widget.policyId,
      page,
      focusVisual: true,
      tableIndex: widget.tableIndex,
    ),
  );
  @override
  void didUpdateWidget(covariant PolicyChartCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.policyId != widget.policyId ||
        oldWidget.api != widget.api ||
        oldWidget.tableIndex != widget.tableIndex ||
        oldWidget.pages.join(',') != widget.pages.join(',')) {
      _images.clear();
      _index = 0;
    }
  }

  void _open() => Navigator.push(
    context,
    MaterialPageRoute(
      builder: (_) => PolicyChartViewer(
        policyId: widget.policyId,
        api: widget.api,
        title: widget.title,
        pages: widget.pages,
        initialIndex: _index,
        imageLoader: _image,
      ),
    ),
  );
  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final pages = widget.pages;
    final page = pages[_index];
    return Container(
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: p.surface,
        border: Border.all(color: p.stroke),
        borderRadius: BorderRadius.circular(18),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  widget.tableIndex != null
                      ? '原文表格'
                      : widget.isSourcePage
                      ? '原版来源页'
                      : '关联图表',
                  style: TextStyle(fontWeight: FontWeight.w600, color: p.ink),
                ),
              ),
              Text(
                pages.length == 1
                    ? '第 $page 页'
                    : pages.last - pages.first + 1 == pages.length
                    ? '第 ${pages.first}–${pages.last} 页'
                    : '共 ${pages.length} 页原文',
                style: TextStyle(fontSize: 12, color: p.muted),
              ),
              IconButton(
                tooltip: '放大此表格',
                onPressed: _open,
                constraints: const BoxConstraints.tightFor(
                  width: 32,
                  height: 32,
                ),
                padding: const EdgeInsets.all(4),
                icon: Icon(Icons.open_in_full, size: 17, color: p.ink),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Text(
            widget.title,
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w600,
              color: p.ink,
            ),
          ),
          const SizedBox(height: 12),
          FutureBuilder<Uint8List>(
            key: ValueKey('${widget.policyId}:$page'),
            future: _image(page),
            builder: (context, snapshot) {
              if (snapshot.connectionState != ConnectionState.done) {
                return const SizedBox(
                  height: 140,
                  child: Center(child: CircularProgressIndicator()),
                );
              }
              if (snapshot.hasError || !snapshot.hasData) {
                return _ChartError(
                  onRetry: () => setState(() {
                    _images.remove(page);
                  }),
                  onOriginal: () => _openCompletePage(
                    context,
                    widget.policyId,
                    widget.api,
                    page,
                  ),
                );
              }
              return Semantics(
                button: true,
                label: '放大图表 · ${widget.title} · 第$page页',
                child: InkWell(
                  onTap: _open,
                  child: AspectRatio(
                    aspectRatio: _pngAspect(snapshot.data!),
                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        Image.memory(
                          snapshot.data!,
                          width: double.infinity,
                          fit: BoxFit.fitWidth,
                          semanticLabel: '保单原始图表第$page页',
                          errorBuilder: (_, _, _) => _ChartError(
                            onRetry: () => setState(() {
                              _images.remove(page);
                            }),
                            onOriginal: () => _openCompletePage(
                              context,
                              widget.policyId,
                              widget.api,
                              page,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              );
            },
          ),
          const SizedBox(height: 10),
          Text(
            widget.tableIndex != null
                ? '表格按原版展示，相关说明见上下文。'
                : pages.length > 1
                ? '本组含多页原文，请逐页核对表格与说明。'
                : '保留原始排版及同页说明。',
            style: TextStyle(fontSize: 12, color: p.muted, height: 1.6),
          ),
          const SizedBox(height: 6),
          Center(
            child: Text(
              '点击图表放大查看',
              style: TextStyle(fontSize: 12, color: p.muted),
            ),
          ),
          if (pages.length > 1)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Wrap(
                alignment: WrapAlignment.center,
                spacing: 6,
                runSpacing: 4,
                children: [
                  for (var i = 0; i < pages.length; i++)
                    ChoiceChip(
                      label: Text('第${pages[i]}页'),
                      selected: i == _index,
                      onSelected: (_) => setState(() => _index = i),
                    ),
                ],
              ),
            ),
          if (widget.showOriginalAction)
            TextButton.icon(
              onPressed: () =>
                  _openCompletePage(context, widget.policyId, widget.api, page),
              icon: const Icon(Icons.open_in_new, size: 15),
              label: const Text('查看本页完整原文'),
            ),
        ],
      ),
    );
  }
}

double _pngAspect(Uint8List bytes) {
  if (bytes.length < 24) return 1;
  final data = ByteData.sublistView(bytes);
  final width = data.getUint32(16), height = data.getUint32(20);
  return width > 0 && height > 0 ? width / height : 1;
}

void _openCompletePage(
  BuildContext context,
  String policyId,
  PolicyApi api,
  int page,
) => Navigator.push(
  context,
  MaterialPageRoute(
    builder: (_) => PolicyDocumentPage(
      policyId: policyId,
      api: api,
      initialPage: page,
      preferOriginalLayout: true,
    ),
  ),
);

class _ChartError extends StatelessWidget {
  const _ChartError({required this.onRetry, required this.onOriginal});
  final VoidCallback onRetry, onOriginal;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 16),
    child: Column(
      children: [
        const Text('图表暂时无法加载', textAlign: TextAlign.center),
        TextButton(onPressed: onRetry, child: const Text('重新加载图表')),
        TextButton(onPressed: onOriginal, child: const Text('查看完整原文')),
      ],
    ),
  );
}

class PolicyChartViewer extends StatefulWidget {
  const PolicyChartViewer({
    super.key,
    required this.policyId,
    required this.api,
    required this.title,
    required this.pages,
    required this.initialIndex,
    required this.imageLoader,
  });
  final String policyId, title;
  final PolicyApi api;
  final List<int> pages;
  final int initialIndex;
  final Future<Uint8List> Function(int) imageLoader;
  @override
  State<PolicyChartViewer> createState() => _PolicyChartViewerState();
}

class _PolicyChartViewerState extends State<PolicyChartViewer> {
  final _transform = TransformationController();
  late int _index;
  late Future<Uint8List> _image;
  Size _viewport = Size.zero;
  @override
  void initState() {
    super.initState();
    _index = widget.initialIndex;
    _image = widget.imageLoader(widget.pages[_index]);
  }

  @override
  void dispose() {
    _transform.dispose();
    super.dispose();
  }

  void _page(int index) => setState(() {
    _index = index;
    _image = widget.imageLoader(widget.pages[index]);
    _transform.value = Matrix4.identity();
  });
  void _zoom(double factor) {
    final center = Offset(_viewport.width / 2, _viewport.height / 2);
    final point = _transform.toScene(center);
    final scale = (_transform.value.getMaxScaleOnAxis() * factor).clamp(
      1.0,
      6.0,
    );
    _transform.value = Matrix4.diagonal3Values(scale, scale, 1)
      ..setTranslationRaw(
        center.dx - point.dx * scale,
        center.dy - point.dy * scale,
        0,
      );
  }

  Widget _button(String label, IconData icon, VoidCallback? action) =>
      IconButton(
        tooltip: label,
        onPressed: action,
        icon: Icon(icon, size: 20),
        constraints: const BoxConstraints(minWidth: 36, minHeight: 40),
        padding: const EdgeInsets.all(6),
      );
  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final page = widget.pages[_index];
    return Scaffold(
      backgroundColor: p.canvas,
      appBar: AppBar(
        leading: IconButton(
          tooltip: '关闭图表',
          onPressed: () => Navigator.pop(context),
          icon: const Icon(Icons.close),
        ),
        title: Text(widget.title, style: const TextStyle(fontSize: 17)),
        actions: [
          IconButton(
            tooltip: '查看本页完整原文',
            onPressed: () =>
                _openCompletePage(context, widget.policyId, widget.api, page),
            icon: const Icon(Icons.open_in_new),
          ),
        ],
      ),
      body: SafeArea(
        child: Column(
          children: [
            Text(
              '保单原始图表 · 第$page页',
              style: TextStyle(color: p.muted, fontSize: 13),
            ),
            if (widget.pages.length > 1)
              Text(
                '本组含多页原文，请逐页核对表头、条件与注释。',
                style: TextStyle(color: p.muted, fontSize: 12, height: 1.8),
              ),
            const SizedBox(height: 12),
            Expanded(
              child: FutureBuilder<Uint8List>(
                future: _image,
                builder: (context, snapshot) {
                  if (snapshot.connectionState != ConnectionState.done) {
                    return const Center(child: CircularProgressIndicator());
                  }
                  if (snapshot.hasError || !snapshot.hasData) {
                    return _ChartError(
                      onRetry: () => setState(() {
                        _image = widget.api.getDocumentPageImage(
                          widget.policyId,
                          page,
                          focusVisual: true,
                        );
                      }),
                      onOriginal: () => _openCompletePage(
                        context,
                        widget.policyId,
                        widget.api,
                        page,
                      ),
                    );
                  }
                  return LayoutBuilder(
                    builder: (context, box) {
                      _viewport = box.biggest;
                      return ClipRect(
                        child: InteractiveViewer(
                          transformationController: _transform,
                          minScale: 1,
                          maxScale: 6,
                          trackpadScrollCausesScale: true,
                          child: SizedBox.expand(
                            child: Image.memory(
                              snapshot.data!,
                              fit: BoxFit.contain,
                              semanticLabel: '放大查看保单原始图表第$page页',
                            ),
                          ),
                        ),
                      );
                    },
                  );
                },
              ),
            ),
            const SizedBox(height: 12),
            Text('双指缩放 · 拖动查看', style: TextStyle(fontSize: 12, color: p.muted)),
            const SizedBox(height: 8),
            Container(
              margin: const EdgeInsets.fromLTRB(12, 0, 12, 14),
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
              decoration: BoxDecoration(
                color: p.surface,
                border: Border.all(color: p.stroke),
                borderRadius: BorderRadius.circular(32),
              ),
              child: Wrap(
                alignment: WrapAlignment.center,
                spacing: 4,
                children: [
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      _button('缩小图表', Icons.remove, () => _zoom(1 / 1.5)),
                      AnimatedBuilder(
                        animation: _transform,
                        builder: (_, _) => SizedBox(
                          width: 46,
                          child: Text(
                            '${(_transform.value.getMaxScaleOnAxis() * 100).round()}%',
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                      _button('放大图表', Icons.add, () => _zoom(1.5)),
                      _button(
                        '适应图表',
                        Icons.fit_screen,
                        () => _transform.value = Matrix4.identity(),
                      ),
                    ],
                  ),
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      _button(
                        '上一张图表',
                        Icons.chevron_left,
                        _index > 0 ? () => _page(_index - 1) : null,
                      ),
                      Text(
                        '${_index + 1} / ${widget.pages.length}',
                        style: TextStyle(color: p.ink, fontSize: 13),
                      ),
                      _button(
                        '下一张图表',
                        Icons.chevron_right,
                        _index < widget.pages.length - 1
                            ? () => _page(_index + 1)
                            : null,
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
