import 'policy_models.dart';

/// A persisted exchange; keep the original answer, conditions and citations.
class PolicyHistoryEntry {
  const PolicyHistoryEntry._({
    required this.id,
    required this.question,
    required this.createdAt,
    this.answer,
    this.claimResult,
  });

  final int id;
  final String question;
  final DateTime createdAt;
  final PolicyAnswer? answer;
  final PolicyClaimResult? claimResult;

  bool get isClaim => claimResult != null;
  String get policyId => answer?.policyId ?? claimResult!.policyId;

  factory PolicyHistoryEntry.fromJson(Map<String, dynamic> json) {
    final id = _positiveInt(json['id']);
    final question = json['question'];
    final rawDate = json['created_at'];
    final date = rawDate is String ? DateTime.tryParse(rawDate) : null;
    if (question is! String || question.trim().isEmpty || date == null) {
      throw const FormatException('Invalid history metadata');
    }
    final response = _object(json['response']);
    PolicyAnswer? answer;
    PolicyClaimResult? claim;
    switch (json['kind']) {
      case 'ask':
        answer = PolicyAnswer.fromJson(response);
        if (answer.query != question) {
          throw const FormatException('History question mismatch');
        }
        break;
      case 'verify_claim':
        claim = PolicyClaimResult.fromJson(response);
        if (claim.claim != question) {
          throw const FormatException('History claim mismatch');
        }
        break;
      default:
        throw const FormatException('Unsupported history kind');
    }
    return PolicyHistoryEntry._(
      id: id,
      question: question,
      createdAt: date,
      answer: answer,
      claimResult: claim,
    );
  }
}

class PolicyHistoryPage {
  const PolicyHistoryPage({
    required this.policyId,
    required this.items,
    this.nextBeforeId,
  });

  final String policyId;
  final List<PolicyHistoryEntry> items;
  final int? nextBeforeId;

  factory PolicyHistoryPage.fromJson(Map<String, dynamic> json) {
    final policyId = json['policy_id'];
    final rawItems = json['items'];
    if (policyId is! String || policyId.isEmpty || rawItems is! List) {
      throw const FormatException('Invalid history page');
    }
    final items = rawItems
        .map((item) => PolicyHistoryEntry.fromJson(_object(item)))
        .toList();
    if (items.any((item) => item.policyId != policyId)) {
      throw const FormatException('History policy mismatch');
    }
    final cursor = json['next_before_id'];
    final nextBeforeId = cursor == null ? null : _positiveInt(cursor);
    if (nextBeforeId != null &&
        (items.isEmpty ||
            !items.any((item) => item.id == nextBeforeId) ||
            items.any((item) => item.id < nextBeforeId))) {
      throw const FormatException('Invalid history cursor');
    }
    return PolicyHistoryPage(
      policyId: policyId,
      items: items,
      nextBeforeId: nextBeforeId,
    );
  }
}

Map<String, dynamic> _object(Object? value) {
  if (value is! Map) throw const FormatException('Expected history object');
  return Map<String, dynamic>.from(value);
}

int _positiveInt(Object? value) {
  if (value is! int || value <= 0) {
    throw const FormatException('Expected positive history ID');
  }
  return value;
}
