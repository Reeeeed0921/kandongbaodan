import 'policy_models.dart';

String normalizedEvidenceId(String value) => value.trim().toUpperCase();

String policyEvidenceLabel(String evidenceId, {int fallbackNumber = 1}) {
  final match = RegExp(
    r'^E([1-9]\d*)$',
    caseSensitive: false,
  ).firstMatch(evidenceId.trim());
  final number = int.tryParse(match?.group(1) ?? '') ?? fallbackNumber;
  const circled = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳';
  return number >= 1 && number <= 20
      ? '依据${circled[number - 1]}'
      : '依据 $number';
}

/// Display-only projection: never changes stored answers or source citations.
class PolicyAnswerPresentation {
  PolicyAnswerPresentation(this.answer, List<PolicyCitation> sources) {
    for (final source in sources) {
      citations.putIfAbsent(
        normalizedEvidenceId(source.evidenceId),
        () => source,
      );
    }
    blocks = _blocks(answer);
    final associations = <String, Set<String>>{};
    String previousContext = '';
    var previousEnd = -1;
    for (final marker in markers.allMatches(answer)) {
      final ids = idsIn(marker.group(0)!);
      final preceding = answer.substring(0, marker.start);
      final adjacent =
          previousEnd >= 0 &&
          answer.substring(previousEnd, marker.start).trim().isEmpty;
      String context;
      if (adjacent) {
        context = previousContext;
      } else if (marker.group(0)!.startsWith('证据')) {
        context = answer
            .substring(marker.end)
            .split(RegExp(r'[。！？；;\n]'))
            .first;
      } else {
        final trimmed = preceding.replaceFirst(RegExp(r'[。！？；;\s]+$'), '');
        context = trimmed.split(RegExp(r'[。！？；;\n]')).last;
      }
      previousContext = context;
      previousEnd = marker.end;
      AnswerBlock? section;
      for (final block in blocks) {
        if (marker.start >= block.start && marker.start < block.end) {
          section = block;
          break;
        }
      }
      final description = _cleanContext(context).isNotEmpty
          ? _cleanContext(context)
          : section?.heading ?? '';
      for (final id in ids) {
        if (!citations.containsKey(id)) {
          missingIds.add(id);
        } else if (description.isNotEmpty) {
          associations.putIfAbsent(id, () => <String>{}).add(description);
        }
      }
    }
    for (final entry in associations.entries) {
      relatedAnswers[entry.key] = entry.value.join('、');
    }
  }

  static final markers = RegExp(
    r'[\[［【]\s*E\d+(?:\s*[,，、]\s*E\d+)*\s*[\]］】]|(?:证据\s*)?\bE\d+\b',
    caseSensitive: false,
  );
  static List<String> idsIn(String marker) =>
      RegExp(r'E\d+', caseSensitive: false)
          .allMatches(marker)
          .map((m) => normalizedEvidenceId(m.group(0)!))
          .toSet()
          .toList();

  final String answer;
  final citations = <String, PolicyCitation>{};
  final missingIds = <String>{};
  final relatedAnswers = <String, String>{};
  late final List<AnswerBlock> blocks;

  String label(String id) => policyEvidenceLabel(
    id,
    fallbackNumber: citations.keys.toList().indexOf(id) + 1,
  );

  static String _cleanContext(String value) => value
      .replaceAll(markers, '')
      .replaceAll(RegExp(r'[#*]'), '')
      .replaceAll(RegExp(r'\s+'), ' ')
      .replaceFirst(RegExp(r'^[，,；;：:\s]+'), '')
      .trim();

  static List<AnswerBlock> _blocks(String value) {
    // Promote only explicit headings. No generated topics or changed sentences.
    final headings = RegExp(
      r'(^|[\n。！？；;])\s*(?:#{1,3}\s*)?(?:\*\*)?([\u4e00-\u9fff]{2,10})(?:\*\*)?[：:](?:\*\*)?\s*',
      multiLine: true,
    ).allMatches(value).toList();
    if (headings.isEmpty) {
      return [AnswerBlock(text: value, start: 0, end: value.length)];
    }
    final result = <AnswerBlock>[];
    final firstStart = headings.first.start;
    if (value.substring(0, firstStart).trim().isNotEmpty) {
      result.add(
        AnswerBlock(
          text: value.substring(0, firstStart),
          start: 0,
          end: firstStart,
        ),
      );
    }
    for (var index = 0; index < headings.length; index++) {
      final match = headings[index];
      final end = index + 1 < headings.length
          ? headings[index + 1].start + headings[index + 1].group(1)!.length
          : value.length;
      result.add(
        AnswerBlock(
          heading: match.group(2),
          text: value.substring(match.end, end).trim(),
          start: match.start,
          end: end,
        ),
      );
    }
    return result;
  }
}

class AnswerBlock {
  const AnswerBlock({
    this.heading,
    required this.text,
    required this.start,
    required this.end,
  });
  final String? heading;
  final String text;
  final int start;
  final int end;
}
