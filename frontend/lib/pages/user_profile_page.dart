import 'package:flutter/material.dart';
import 'feature_unavailable_page.dart';

class UserProfilePage extends StatelessWidget {
  const UserProfilePage({super.key, this.initialProfile});
  final Map<String, dynamic>? initialProfile;

  @override
  Widget build(BuildContext context) => const FeatureUnavailablePage(
    title: '个人情况分析',
    message: '个人情况分析尚未开放，暂不收集或保存您的年龄、收入等信息。您可以继续查看保单摘要，并围绕合同条款提问。',
  );
}
