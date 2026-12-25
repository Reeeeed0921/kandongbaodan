import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../models/policy_models.dart';
import '../services/policy_api.dart';
import 'policy_chart_card.dart';

/// A display-only projection; the API's complete text remains in analysis.
class PolicySourceBlocks extends StatelessWidget {
  const PolicySourceBlocks({
    super.key,
    required this.blocks,
    required this.fallbackText,
    this.policyId,
    this.api,
    this.showOriginalAction = true,
    this.fontSize = 14,
    this.onOpenPage,
  });
  final List<PolicyDisplayBlock> blocks;
  final String fallbackText;
  final String? policyId;
  final PolicyApi? api;
  final bool showOriginalAction;
  final double fontSize;
  final ValueChanged<int>? onOpenPage;
  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final shown = blocks.isEmpty
        ? [PolicyDisplayBlock(kind: 'text', text: fallbackText)]
        : blocks;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final block in shown)
          if (block.kind == 'table' &&
              block.pageNumber != null &&
              block.tableIndex != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: policyId == null
                  ? OutlinedButton.icon(
                      onPressed: onOpenPage == null
                          ? null
                          : () => onOpenPage!(block.pageNumber!),
                      icon: const Icon(Icons.table_chart_outlined),
                      label: Text('查看第 ${block.pageNumber} 页原版'),
                    )
                  : PolicyChartCard(
                      policyId: policyId!,
                      api: api ?? PolicyApi.instance,
                      title: '表格 ${block.tableIndex! + 1}',
                      pages: [block.pageNumber!],
                      tableIndex: block.tableIndex,
                      showOriginalAction: showOriginalAction,
                    ),
            )
          else if (block.text.trim().isNotEmpty)
            SelectableText(
              block.text,
              style: TextStyle(fontSize: fontSize, height: 1.85, color: p.ink),
            ),
      ],
    );
  }
}
