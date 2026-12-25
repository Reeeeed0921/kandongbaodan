import 'package:flutter/material.dart';
import 'feature_unavailable_page.dart';

class AnalysisPreviewPage extends StatelessWidget {
  const AnalysisPreviewPage({super.key});

  @override
  Widget build(BuildContext context) => const FeatureUnavailablePage(
    title: '深度报告预览',
    message: '个性化深度报告尚未开放。已上传保单的合同摘要和条款依据，可以从“我的保单”查看。',
  );
}
