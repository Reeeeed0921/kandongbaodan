import 'package:flutter/material.dart';

/// Reserved product pages stay explicit until their server capability exists.
class FeatureUnavailablePage extends StatelessWidget {
  const FeatureUnavailablePage({
    super.key,
    required this.title,
    required this.message,
  });
  final String title;
  final String message;

  @override
  Widget build(BuildContext context) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 430),
      child: Scaffold(
        appBar: AppBar(title: Text(title)),
        body: ListView(
          padding: const EdgeInsets.all(24),
          children: [
            const Icon(
              Icons.hourglass_empty_rounded,
              size: 48,
              color: Color(0xFF168BFF),
            ),
            const SizedBox(height: 24),
            Text(message, style: const TextStyle(fontSize: 17, height: 1.7)),
            const SizedBox(height: 24),
            FilledButton(
              onPressed: () => Navigator.maybePop(context),
              child: const Text('返回'),
            ),
          ],
        ),
      ),
    ),
  );
}
