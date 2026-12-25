import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../models/policy_answer_presentation.dart';

class PolicyAnswerBody extends StatelessWidget {
  const PolicyAnswerBody({
    super.key,
    required this.presentation,
    required this.onOpenEvidence,
  });
  final PolicyAnswerPresentation presentation;
  final ValueChanged<String> onOpenEvidence;

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    return SelectionArea(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var i = 0; i < presentation.blocks.length; i++) ...[
            if (i > 0) const SizedBox(height: 22),
            if (presentation.blocks[i].heading != null) ...[
              Text(
                presentation.blocks[i].heading!,
                style: TextStyle(
                  fontSize: 17,
                  height: 1.45,
                  fontWeight: FontWeight.w600,
                  color: p.ink,
                ),
              ),
              const SizedBox(height: 7),
            ],
            Text.rich(
              TextSpan(children: _spans(context, presentation.blocks[i].text)),
              style: TextStyle(fontSize: 16, height: 1.75, color: p.ink),
            ),
          ],
        ],
      ),
    );
  }

  List<InlineSpan> _spans(BuildContext context, String text) {
    final spans = <InlineSpan>[];
    var end = 0;
    for (final marker in PolicyAnswerPresentation.markers.allMatches(text)) {
      if (marker.start > end) {
        spans.add(TextSpan(text: text.substring(end, marker.start)));
      }
      for (final id in PolicyAnswerPresentation.idsIn(marker.group(0)!)) {
        final citation = presentation.citations[id];
        final p = AppPalette.of(context);
        spans.add(
          WidgetSpan(
            alignment: PlaceholderAlignment.middle,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 3, vertical: 2),
              child: Tooltip(
                message: citation == null
                    ? '本条引用未返回来源，暂时无法定位'
                    : '查看${presentation.label(id)}的引用来源',
                child: Semantics(
                  button: citation != null,
                  label: citation == null
                      ? '依据待核对'
                      : '${presentation.label(id)}，查看合同依据',
                  child: Material(
                    color: p.soft.withValues(alpha: .75),
                    borderRadius: BorderRadius.circular(10),
                    child: InkWell(
                      key: ValueKey('inline-evidence-$id'),
                      borderRadius: BorderRadius.circular(10),
                      onTap: citation == null ? null : () => onOpenEvidence(id),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 8,
                          vertical: 4,
                        ),
                        child: Text(
                          citation == null ? '依据待核对' : presentation.label(id),
                          style: TextStyle(
                            fontSize: 12,
                            height: 1.3,
                            color: citation == null ? p.muted : p.ink,
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      }
      end = marker.end;
    }
    if (end < text.length) spans.add(TextSpan(text: text.substring(end)));
    return spans;
  }
}
