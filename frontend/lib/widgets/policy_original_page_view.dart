import 'dart:typed_data';
import 'package:flutter/material.dart';
import '../services/policy_api.dart';

class PolicyOriginalPageView extends StatefulWidget {
  const PolicyOriginalPageView({
    super.key,
    required this.api,
    required this.policyId,
    required this.page,
    required this.onOpenPdf,
    this.focusVisual = false,
  });
  final PolicyApi api;
  final String policyId;
  final int page;
  final VoidCallback onOpenPdf;
  final bool focusVisual;
  @override
  State<PolicyOriginalPageView> createState() => _PolicyOriginalPageViewState();
}

class _PolicyOriginalPageViewState extends State<PolicyOriginalPageView> {
  final _transform = TransformationController();
  late Future<Uint8List> _image;
  @override
  void initState() {
    super.initState();
    _load();
  }

  void _load() {
    _image = widget.api.getDocumentPageImage(
      widget.policyId,
      widget.page,
      focusVisual: widget.focusVisual,
    );
    _transform.value = Matrix4.identity();
  }

  @override
  void didUpdateWidget(covariant PolicyOriginalPageView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.page != oldWidget.page ||
        widget.policyId != oldWidget.policyId ||
        widget.focusVisual != oldWidget.focusVisual ||
        widget.api != oldWidget.api) {
      _load();
    }
  }

  @override
  void dispose() {
    _transform.dispose();
    super.dispose();
  }

  void _zoom(double factor) {
    final scale = (_transform.value.getMaxScaleOnAxis() * factor).clamp(
      1.0,
      6.0,
    );
    _transform.value = Matrix4.diagonal3Values(scale, scale, 1);
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<Uint8List>(
    future: _image,
    builder: (context, snapshot) {
      if (snapshot.connectionState != ConnectionState.done) {
        return const Center(child: CircularProgressIndicator());
      }
      if (snapshot.hasError || !snapshot.hasData) {
        return Center(
          child: SingleChildScrollView(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Text(
                    '原版页面暂时无法显示，请重试或打开原始PDF。',
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 12),
                  FilledButton(
                    onPressed: () => setState(_load),
                    child: const Text('重新加载原版'),
                  ),
                  TextButton(
                    onPressed: widget.onOpenPdf,
                    child: const Text('打开原始 PDF'),
                  ),
                ],
              ),
            ),
          ),
        );
      }
      return Column(
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              IconButton(
                tooltip: '缩小原版页面',
                onPressed: () => _zoom(1 / 1.5),
                icon: const Icon(Icons.zoom_out),
              ),
              TextButton(
                onPressed: () => _transform.value = Matrix4.identity(),
                child: const Text('适应页面'),
              ),
              IconButton(
                tooltip: '放大原版页面',
                onPressed: () => _zoom(1.5),
                icon: const Icon(Icons.zoom_in),
              ),
            ],
          ),
          Expanded(
            child: ClipRect(
              child: InteractiveViewer(
                transformationController: _transform,
                minScale: 1,
                maxScale: 6,
                trackpadScrollCausesScale: true,
                child: SizedBox.expand(
                  child: ColoredBox(
                    color: Colors.white,
                    child: Image.memory(
                      snapshot.data!,
                      fit: BoxFit.contain,
                      alignment: Alignment.topCenter,
                      semanticLabel: '原始PDF第${widget.page}页，保留表头、行列与注释',
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      );
    },
  );
}
