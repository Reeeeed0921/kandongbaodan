import 'policy_models.dart';

/// Flutter-facing R5 contracts. Unknown enum values remain displayable strings.
class RadarOverview {
  RadarOverview.fromJson(Map<String, dynamic> j)
    : status = j['radar_status'] as String,
      policyCount = j['monitored_policy_count'] as int,
      unreadCount = j['new_related_count'] as int,
      lastScannedAt = radarDate(j['last_scanned_at']);
  final String status;
  final int policyCount, unreadCount;
  final DateTime? lastScannedAt;
}

class RadarUserState {
  RadarUserState.fromJson(Map<String, dynamic> j)
    : eventId = j['event_id'] as String,
      isRead = j['is_read'] as bool,
      isSaved = j['is_saved'] as bool,
      updatedAt = radarDate(j['updated_at']);
  final String eventId;
  final bool isRead, isSaved;
  final DateTime? updatedAt;
}

class RadarRelevance {
  RadarRelevance.fromJson(Map<String, dynamic> j)
    : matchStatus = j['match_status'] as String?,
      level = j['level'] as String?,
      explanation = j['explanation'] as String?,
      explanationStatus = j['explanation_status'] as String,
      explanationPolicyId = j['explanation_policy_id'] as String?,
      topics = radarStrings(j['matched_topics']),
      limitations = radarStrings(j['limitations']);
  final String? matchStatus, level, explanation, explanationPolicyId;
  final String explanationStatus;
  final List<String> topics, limitations;
}

class RadarVerification {
  RadarVerification.fromJson(Map<String, dynamic> j)
    : sourceStatus = j['source_status'] as String,
      allegationStatus = j['allegation_status'] as String?,
      informationBasis = j['information_basis'] as String?;
  final String sourceStatus;
  final String? allegationStatus, informationBasis;
}

class RadarClause {
  RadarClause.fromJson(Map<String, dynamic> j)
    : evidenceId = j['evidence_id'] as String,
      chunkId = j['chunk_id'] as String,
      pageStart = j['page_start'] as int,
      pageEnd = j['page_end'] as int,
      sectionTitle = j['section_title'] as String?,
      excerpt = j['excerpt'] as String,
      matchReason = j['match_reason'] as String?,
      relevanceReason = j['relevance_reason'] as String?;
  final String evidenceId, chunkId, excerpt;
  final int pageStart, pageEnd;
  final String? sectionTitle, matchReason, relevanceReason;
  String get pageLabel =>
      pageStart == pageEnd ? '第 $pageStart 页' : '第 $pageStart–$pageEnd 页';
}

/// Detail-only explanation fields are nullable on feed policy entries.
class RadarPolicy {
  RadarPolicy.fromJson(Map<String, dynamic> j)
    : id = j['policy_id'] as String,
      level = j['relevance_level'] as String?,
      topics = radarStrings(j['matched_topics']),
      clauses = radarObjects(j['clauses'], RadarClause.fromJson),
      matchStatus = j['match_status'] as String?,
      explanationStatus = j['explanation_status'] as String?,
      explanation = j['explanation'] as String?,
      limitations = radarStrings(j['limitations']);
  final String id;
  final String? level, matchStatus, explanationStatus, explanation;
  final List<String> topics, limitations;
  final List<RadarClause> clauses;
}

class RadarSource {
  RadarSource.fromJson(Map<String, dynamic> j)
    : id = j['source_id'] as String,
      name = j['name'] as String,
      url = j['url'] as String,
      type = j['source_type'] as String,
      verificationStatus = j['verification_status'] as String,
      publishedAt = radarDate(j['published_at']),
      isPrimary = j['is_primary'] as bool;
  final String id, name, url, type, verificationStatus;
  final DateTime? publishedAt;
  final bool isPrimary;
}

class RadarEvent {
  RadarEvent.fromJson(Map<String, dynamic> j)
    : id = j['id'] as String,
      title = j['title'] as String,
      summary = j['summary'] as String,
      type = j['event_type'] as String,
      publishedAt = DateTime.parse(j['published_at'] as String),
      relevance = RadarRelevance.fromJson(radarObject(j['relevance'])),
      verification = RadarVerification.fromJson(radarObject(j['verification'])),
      policies = radarObjects(j['matched_policies'], RadarPolicy.fromJson),
      sources = radarObjects(j['sources'], RadarSource.fromJson),
      actionLevel = radarObject(j['action'])['level'] as String,
      guidance = radarStrings(radarObject(j['action'])['guidance']),
      userState = RadarUserState.fromJson(radarObject(j['user_state']));
  final String id, title, summary, type, actionLevel;
  final DateTime publishedAt;
  final RadarRelevance relevance;
  final RadarVerification verification;
  final List<RadarPolicy> policies;
  final List<RadarSource> sources;
  final List<String> guidance;
  final RadarUserState userState;
}

class RadarFeed {
  RadarFeed.fromJson(Map<String, dynamic> j)
    : tab = j['tab'] as String,
      items = radarObjects(j['items'], RadarEvent.fromJson),
      nextCursor = j['next_cursor'] as String?;
  final String tab;
  final List<RadarEvent> items;
  final String? nextCursor;
}

Map<String, dynamic> radarObject(Object? value) =>
    Map<String, dynamic>.from(value as Map);
List<T> radarObjects<T>(
  Object? value,
  T Function(Map<String, dynamic>) parse,
) => value == null
    ? []
    : (value as List).map((v) => parse(radarObject(v))).toList();
List<String> radarStrings(Object? value) =>
    value == null ? [] : (value as List).cast<String>();
DateTime? radarDate(Object? value) =>
    value == null ? null : DateTime.parse(value as String);

const radarEventTypes = <String, String>{
  'claim_dispute': '理赔争议',
  'regulation': '监管动态',
  'company_notice': '公司公告',
  'court_case': '司法案例',
  'consumer_complaint': '消费者投诉',
  'media_report': '媒体报道',
};
String radarTime(DateTime? value) {
  if (value == null) return '暂无完整扫描记录';
  final d = value.toLocal();
  String two(int n) => n.toString().padLeft(2, '0');
  return '${d.year}.${two(d.month)}.${two(d.day)} ${two(d.hour)}:${two(d.minute)}';
}

String radarSourceLabel(String status) => switch (status) {
  'source_verified' => '来源已核验',
  'corroborated' => '多源印证',
  'unverified' => '来源未核验',
  _ => '来源核验状态待确认',
};
String radarAllegationLabel(String? status) => switch (status) {
  'unconfirmed' => '主张尚未确认',
  'confirmed' => '主张已确认',
  'refuted' => '主张已被否定',
  'not_applicable' => '无适用的争议主张',
  _ => '主张状态未提供',
};

String radarInformationBasisLabel(String? basis) => switch (basis) {
  'regulatory_finding' => '监管认定',
  'judicial_finding' => '司法认定',
  'consumer_allegation' => '消费者主张',
  'company_statement' => '公司声明',
  'media_report' => '媒体报道',
  'unconfirmed' => '尚未确认',
  _ => '事实依据暂未明确',
};

String radarRelevanceLabel(String? level) => switch (level) {
  'high' => '条款关联程度：高',
  'medium' => '条款关联程度：中',
  'low' => '条款关联程度：低',
  _ => '条款关联程度：暂未明确',
};

class RadarWebArticle {
  RadarWebArticle.fromJson(Map<String, dynamic> j)
    : title = j['title'] as String,
      url = j['url'] as String,
      siteName = j['site_name'] as String,
      publishedOn = j['published_on'] as String?,
      dateBasis = j['date_basis'] as String,
      content = j['content'] as String,
      quote = j['evidence_quote'] as String,
      eventType = j['event_type'] as String?,
      analysisStatus = j['analysis_status'] as String;
  final String title, url, siteName, dateBasis, content, quote, analysisStatus;
  final String? publishedOn, eventType;
}

class RadarWebJob {
  RadarWebJob.fromJson(Map<String, dynamic> j)
    : id = j['id'] as String,
      category = j['category'] as String,
      days = j['lookback_days'] as int,
      status = j['status'] as String,
      stage = j['stage'] as String,
      message = j['message'] as String,
      checkedCount = j['checked_count'] as int,
      cached = j['cached'] as bool,
      policyMatchingStatus = j['policy_matching_status'] as String?,
      items = radarObjects(j['items'], RadarWebArticle.fromJson);
  final String id, category, status, stage, message;
  final int days, checkedCount;
  final bool cached;
  final List<RadarWebArticle> items;
  bool get running =>
      status == 'running' || policyMatchingStatus == 'processing';
  final String? policyMatchingStatus;
}

/// Read-only cached policy projection. Its absence of events never hides it.
class RadarPolicyCard {
  RadarPolicyCard.fromJson(Map<String, dynamic> j)
    : id = j['policy_id'] as String,
      originalFilename = j['original_filename'] as String,
      uploadedAt = radarDate(j['uploaded_at']),
      insuredPerson = j['insured_person'] == null
          ? null
          : InsuredPersonInfo.fromJson(radarObject(j['insured_person'])),
      status = j['status'] as String,
      stage = j['stage'] as String?,
      error = j['error'] as String?,
      summaryStatus = j['summary_status'] as String,
      productName = j['product_name'] as String?,
      insurer = j['insurer'] as String?,
      insuranceType = j['insurance_type'] as String?,
      coverages = radarObjects(
        j['major_coverages'],
        RadarCoveragePreview.fromJson,
      ),
      relatedEventCount = j['related_event_count'] as int,
      discoveryCheck = RadarDiscoveryCheck.fromJson(
        j['discovery_check'] is Map ? radarObject(j['discovery_check']) : {},
      ),
      matchedTopics = radarStrings(j['matched_topics']);
  final String id, originalFilename, status, summaryStatus;
  final String? stage, error, productName, insurer, insuranceType;
  final DateTime? uploadedAt;
  final InsuredPersonInfo? insuredPerson;
  final List<RadarCoveragePreview> coverages;
  final int relatedEventCount;
  final RadarDiscoveryCheck discoveryCheck;
  final List<String> matchedTopics;
  bool get isReady => status == 'ready';
  String get summaryMessage => switch (summaryStatus) {
    'available' => '查看已有保单内容',
    'not_generated' => '尚未生成保单摘要，可进入保单分析',
    'pending' => '保单内容待分析，可进入后继续处理',
    _ => '当前摘要暂不可展示，可先查看原文',
  };

  String get displayName => productName?.trim().isNotEmpty == true
      ? productName!.trim()
      : originalFilename.trim().isNotEmpty
      ? originalFilename
      : '未命名保单';
  String get statusLabel => switch (status) {
    'ready' => '已解析',
    'failed' => '分析未完成',
    'uploaded' => '已上传，等待分析',
    'processing' => '正在分析',
    _ => '状态待确认',
  };
}

class RadarCoveragePreview {
  RadarCoveragePreview.fromJson(Map<String, dynamic> j)
    : title = j['title'] as String,
      summary = j['summary'] as String;
  final String title, summary;
}

class RadarPolicyDetail {
  RadarPolicyDetail.fromJson(Map<String, dynamic> j)
    : policy = RadarPolicyCard.fromJson(radarObject(j['policy'])),
      summary = j['summary'] == null
          ? null
          : PolicySummary.fromJson(radarObject(j['summary'])),
      events = radarObjects(j['events'], RadarEvent.fromJson),
      discoveryEvents = radarObjects(
        j['discovery_events'],
        RadarPrivateEvent.fromJson,
      );
  final RadarPolicyCard policy;
  final PolicySummary? summary;
  final List<RadarEvent> events;
  final List<RadarPrivateEvent> discoveryEvents;
}

class RadarDiscoveryCheck {
  RadarDiscoveryCheck.fromJson(Map<String, dynamic> json)
    : status = json['status'] as String? ?? 'not_compared',
      sourceCount = json['source_count'] as int? ?? 0,
      checkedCount = json['checked_count'] as int? ?? 0,
      matchedCount = json['matched_count'] as int? ?? 0,
      insufficientCount = json['insufficient_count'] as int? ?? 0,
      failedCount = json['failed_count'] as int? ?? 0,
      message = json['message'] as String?,
      lastCheckedAt = radarDate(json['last_checked_at']);
  final String status;
  final int sourceCount,
      checkedCount,
      matchedCount,
      insufficientCount,
      failedCount;
  final DateTime? lastCheckedAt;
  final String? message;
  String get label =>
      message ??
      switch (status) {
        'processing' => '正在比对已发现资讯',
        'no_evidence' => '已比对 $checkedCount 条，暂未找到合同依据',
        'matched' => '已比对 $checkedCount 条，找到 $matchedCount 条合同关联',
        'partial_failed' => '已比对 $checkedCount 条，部分资讯暂未完成比对',
        'failed' => '资讯比对暂未完成，可稍后重试',
        _ => sourceCount == 0 ? '暂无已发现资讯可比对' : '尚未比对已发现资讯',
      };
}

/// Private discovery evidence. It is never presented as a reviewed publication.
class RadarPrivateEvent {
  RadarPrivateEvent.fromJson(Map<String, dynamic> json)
    : policyId = json['policy_id'] as String,
      quote = json['evidence_quote'] as String,
      sourceId = json['source_id'] as String,
      title = json['title'] as String,
      url = json['url'] as String,
      siteName = json['site_name'] as String,
      publishedOn = json['published_on'] as String?,
      dateBasis = json['date_basis'] as String,
      type = json['event_type'] as String?,
      sourceStatus = json['source_status'] as String,
      matchReason = json['match_reason'] as String,
      topics = radarStrings(json['matched_topics']),
      clauses = radarObjects(json['clauses'], RadarClause.fromJson);
  final String policyId,
      quote,
      sourceId,
      title,
      url,
      siteName,
      dateBasis,
      sourceStatus,
      matchReason;
  final String? publishedOn, type;
  final List<String> topics;
  final List<RadarClause> clauses;
}
