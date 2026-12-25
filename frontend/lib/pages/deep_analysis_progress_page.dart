import 'package:flutter/material.dart';
import 'feature_unavailable_page.dart';

class DeepAnalysisProgressPage extends StatelessWidget {
  const DeepAnalysisProgressPage({super.key, required this.profile});
  final Map<String, dynamic> profile;

  @override
  Widget build(BuildContext context) => const FeatureUnavailablePage(
    title: '个性化分析',
    message: '结合个人情况的分析尚未开放。当前可用的是基于合同原文的保单摘要、问答和销售说法核查。',
  );
}
