import 'package:flutter/material.dart';

import '../models/policy_models.dart';

String policyCitationPageLabel(PolicyCitation citation) {
  if (citation.pageStart <= 0) return '页码待核对';
  if (citation.pageEnd > citation.pageStart) {
    return '第 ${citation.pageStart}–${citation.pageEnd} 页';
  }
  return '第 ${citation.pageStart} 页';
}

Future<void> showPolicyEvidenceSheet(
  BuildContext context, {
  required String title,
  required List<PolicyCitation> citations,
  ValueChanged<PolicyCitation>? onOpenCitation,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    constraints: const BoxConstraints(maxWidth: 430),
    backgroundColor: const Color(0xFFF6F8FB),
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(26)),
    ),
    builder: (sheetContext) => SafeArea(
      top: false,
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(sheetContext).height * 0.82,
        ),
        child: ListView(
          shrinkWrap: true,
          padding: const EdgeInsets.fromLTRB(20, 20, 20, 26),
          children: [
            Center(
              child: Container(
                width: 42,
                height: 5,
                decoration: BoxDecoration(
                  color: const Color(0xFFD5DCE6),
                  borderRadius: BorderRadius.circular(8),
                ),
              ),
            ),
            const SizedBox(height: 20),
            Text(
              title,
              style: const TextStyle(
                fontSize: 21,
                fontWeight: FontWeight.bold,
                color: Color(0xFF253247),
              ),
            ),
            const SizedBox(height: 7),
            const Text(
              '以下页码及原文来自这份合同，请结合上下文核对。',
              style: TextStyle(fontSize: 13, color: Color(0xFF68778D)),
            ),
            const SizedBox(height: 18),
            if (citations.isEmpty)
              const _EmptyEvidence()
            else
              for (final citation in citations) ...[
                _EvidenceCard(
                  citation: citation,
                  onOpen: onOpenCitation == null
                      ? null
                      : () {
                          Navigator.pop(sheetContext);
                          onOpenCitation(citation);
                        },
                ),
                const SizedBox(height: 12),
              ],
          ],
        ),
      ),
    ),
  );
}

class _EmptyEvidence extends StatelessWidget {
  const _EmptyEvidence();

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(18),
    decoration: BoxDecoration(
      color: Colors.white,
      borderRadius: BorderRadius.circular(16),
    ),
    child: const Text(
      '当前条目没有可展示的合同引用。请以合同原文为准。',
      style: TextStyle(color: Color(0xFF53647B), height: 1.5),
    ),
  );
}

class _EvidenceCard extends StatelessWidget {
  const _EvidenceCard({required this.citation, this.onOpen});

  final PolicyCitation citation;
  final VoidCallback? onOpen;

  @override
  Widget build(BuildContext context) {
    final excerpt = citation.text.trim();
    return Container(
      padding: const EdgeInsets.all(17),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFFE5EAF1)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            policyCitationPageLabel(citation),
            style: const TextStyle(
              color: Color(0xFF168BFF),
              fontWeight: FontWeight.w700,
              fontSize: 14,
            ),
          ),
          const SizedBox(height: 10),
          Text(
            excerpt.isEmpty ? '当前接口仅返回引用页码，请打开合同查看原文。' : excerpt,
            style: const TextStyle(
              fontSize: 15,
              height: 1.6,
              color: Color(0xFF253247),
            ),
          ),
          if (onOpen != null) ...[
            const SizedBox(height: 8),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: onOpen,
                icon: const Icon(Icons.open_in_new_rounded, size: 17),
                label: const Text('查看原始合同'),
              ),
            ),
          ],
        ],
      ),
    );
  }
}
