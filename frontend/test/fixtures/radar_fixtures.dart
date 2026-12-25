import 'dart:convert';
import 'package:http/http.dart' as http;

Map<String, Object?> radarOverviewJson({String status = 'completed'}) => {
  'radar_status': status,
  'monitored_policy_count': 1,
  'new_related_count': 1,
  'last_scanned_at': '2026-10-27T01:00:00Z',
};
Map<String, Object?> radarStateJson({
  String id = 'e1',
  bool read = false,
  bool saved = false,
}) => {'event_id': id, 'is_read': read, 'is_saved': saved, 'updated_at': null};
Map<String, Object?> radarEventJson({
  String id = 'e1',
  bool detail = false,
  bool related = true,
}) => {
  'id': id,
  'title': '测试事件：核对重疾定义',
  'summary': '这是一条仅用于测试的合成事件摘要。',
  'event_type': 'claim_dispute',
  'published_at': '2026-10-27T00:00:00Z',
  'relevance': {
    'match_status': related ? 'matched' : null,
    'level': related ? 'low' : null,
    'explanation': null,
    'explanation_status': related ? 'pending' : 'not_applicable',
    'explanation_policy_id': related ? 'p1' : null,
    'matched_topics': <String>[],
    'limitations': <String>[],
  },
  'verification': {
    'source_status': 'source_verified',
    'allegation_status': 'unconfirmed',
    'information_basis': 'consumer_allegation',
  },
  'matched_policies': [
    if (related)
      {
        'policy_id': 'p1',
        'relevance_level': 'low',
        'matched_topics': ['疾病定义'],
        'clauses': [
          {
            'evidence_id': 'ev1',
            'chunk_id': 'c1',
            'page_start': 2,
            'page_end': 3,
            'section_title': '重疾条款',
            'excerpt': '测试合同原文：请核对完整疾病定义。',
            'match_reason': '具体疾病和定义主题对应',
            'relevance_reason': null,
          },
        ],
        if (detail) ...{
          'match_status': 'matched',
          'explanation_status': 'pending',
          'explanation': '合同匹配规则说明',
          'limitations': ['测试限制说明'],
        },
      },
  ],
  if (detail)
    'sources': [
      {
        'source_id': 's1',
        'name': '测试来源',
        'url': 'https://example.com/article',
        'source_type': 'media',
        'verification_status': 'source_verified',
        'published_at': null,
        'is_primary': true,
      },
    ],
  'action': {
    'level': 'info',
    'guidance': ['请核对合同完整条款'],
  },
  'user_state': radarStateJson(id: id),
};
Map<String, Object?> radarFeedJson({
  String tab = 'mine',
  List<Object?>? items,
  String? cursor,
}) => {
  'tab': tab,
  'items': items ?? [radarEventJson(related: tab == 'mine')],
  'next_cursor': cursor,
};
http.Response radarResponse(Object value, [int status = 200]) => http.Response(
  jsonEncode(value),
  status,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

Map<String, Object?> radarPolicyCardJson({
  String id = 'p1',
  String status = 'ready',
  int count = 0,
}) => {
  'policy_id': id,
  'original_filename': '保单$id.pdf',
  'uploaded_at': '2026-11-15T00:00:00Z',
  'insured_person': {'name': '参保人$id', 'relationship': '本人'},
  'status': status,
  'stage': status == 'ready' ? 'ready' : null,
  'error': null,
  'summary_status': status == 'ready' ? 'available' : 'pending',
  'product_name': status == 'ready' ? '保障产品$id' : null,
  'insurer': null,
  'insurance_type': null,
  'major_coverages': status == 'ready'
      ? [
          {'title': '住院保障', 'summary': '缓存合同摘要$id'},
        ]
      : [],
  'related_event_count': count,
  'matched_topics': <String>[],
};
