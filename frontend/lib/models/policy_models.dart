import 'dart:typed_data';

/// A file selected by the user for one policy upload.
class UploadAttachment {
  const UploadAttachment({required this.name, required this.bytes});

  final String name;
  final Uint8List bytes;
}

class InsuredPersonInfo {
  const InsuredPersonInfo({required this.name, required this.relationship});

  final String name;
  final String relationship;

  String get label => '$relationship · $name';

  Map<String, String> toJson() => {'name': name, 'relationship': relationship};

  factory InsuredPersonInfo.fromJson(Map<String, dynamic> json) =>
      InsuredPersonInfo(
        name: _requiredString(json, 'name'),
        relationship: _requiredString(json, 'relationship'),
      );
}

class PolicyRecord {
  const PolicyRecord({
    required this.policyId,
    required this.originalFilename,
    required this.status,
    this.stage,
    this.error,
    this.uploadedAt,
    this.attachmentCount,
    this.insuredPerson,
    this.summaryInfo,
    this.paymentRequired = false,
    this.hasPaymentState = false,
  });

  final String policyId;
  final String originalFilename;
  final String status;
  final String? stage;
  final String? error;
  final DateTime? uploadedAt;
  final int? attachmentCount;
  final InsuredPersonInfo? insuredPerson;
  final PolicyListSummaryInfo? summaryInfo;
  final bool paymentRequired;
  final bool hasPaymentState;
  bool get isAwaitingPayment =>
      paymentRequired && !isReady && status == 'uploaded';

  String get basicInfoLabel => isAwaitingPayment
      ? '付款确认后开始分析'
      : summaryInfo?.displayLabel ??
            (isReady
                ? '摘要信息待同步'
                : isFailed
                ? '基础信息暂不可用'
                : '保险公司、险种分析中');

  bool get isReady => status == 'ready';
  bool get isFailed => status == 'failed';

  factory PolicyRecord.fromJson(Map<String, dynamic> json) => PolicyRecord(
    policyId: _requiredString(json, 'policy_id'),
    originalFilename: _string(json['original_filename']),
    status: _requiredString(json, 'status'),
    paymentRequired: json['payment_required'] == true,
    hasPaymentState: json.containsKey('payment_required'),
    stage: _nullableString(json['stage']),
    error: _nullableString(json['error']),
    uploadedAt: _dateTime(json['uploaded_at']),
    attachmentCount: _nullableInt(json['attachment_count']),
    summaryInfo: json['summary_info'] is Map
        ? PolicyListSummaryInfo.fromJson(_map(json['summary_info']))
        : null,
    insuredPerson: json['insured_person'] == null
        ? null
        : InsuredPersonInfo.fromJson(_map(json['insured_person'])),
  );
}

/// Small cached-summary projection supplied with the list, not a generation request.
class PolicyListSummaryInfo {
  const PolicyListSummaryInfo({
    required this.status,
    this.insurer,
    this.insuranceType,
  });
  final String status;
  final PolicyListFact? insurer;
  final PolicyListFact? insuranceType;

  factory PolicyListSummaryInfo.fromJson(Map<String, dynamic> json) =>
      PolicyListSummaryInfo(
        status: _string(json['status']),
        insurer: json['insurer'] is Map
            ? PolicyListFact.fromJson(_map(json['insurer']))
            : null,
        insuranceType: json['insurance_type'] is Map
            ? PolicyListFact.fromJson(_map(json['insurance_type']))
            : null,
      );

  String get displayLabel => switch (status) {
    'pending' => '保险公司、险种分析中',
    'not_generated' => '摘要待生成，暂未获取公司与险种',
    'available' =>
      '${_factLabel(insurer, '保险公司')} · ${_factLabel(insuranceType, '险种', isType: true)}',
    _ => '基础信息暂不可用',
  };

  static String _factLabel(
    PolicyListFact? fact,
    String name, {
    bool isType = false,
  }) {
    final value = fact?.value?.trim() ?? '';
    if (fact?.status == 'found' && value.isNotEmpty) {
      return isType ? policyInsuranceTypeLabel(value) : value;
    }
    return switch (fact?.status) {
      'not_found' => '未识别到$name',
      'missing_material' => '$name需补充材料',
      'not_applicable' => '$name不适用',
      _ => '$name待核对',
    };
  }
}

class PolicyListFact {
  const PolicyListFact({required this.status, this.value});
  final String status;
  final String? value;
  factory PolicyListFact.fromJson(Map<String, dynamic> json) => PolicyListFact(
    status: _string(json['status']),
    value: _nullableString(json['value']),
  );
}

String policyInsuranceTypeLabel(String value) => switch (value) {
  'critical_illness' => '重大疾病保险',
  'medical' => '医疗保险',
  'life' => '人寿保险',
  'annuity' => '年金保险',
  'accident' => '意外保险',
  'other' => '其他保险',
  'unclear' => '类型不明确',
  _ => '险种待核对',
};

class PolicyStatus {
  const PolicyStatus({
    required this.policyId,
    required this.status,
    this.stage,
    this.error,
    this.updatedAt,
    this.paymentRequired = false,
  });

  final String policyId;
  final String status;
  final String? stage;
  final String? error;
  final DateTime? updatedAt;
  final bool paymentRequired;

  bool get isReady => status == 'ready';
  bool get isFailed => status == 'failed';

  factory PolicyStatus.fromJson(Map<String, dynamic> json) => PolicyStatus(
    policyId: _requiredString(json, 'policy_id'),
    status: _requiredString(json, 'status'),
    paymentRequired: json['payment_required'] == true,
    stage: _nullableString(json['stage']),
    error: _nullableString(json['error']),
    updatedAt: _dateTime(json['updated_at']),
  );
}

/// Backend-supplied provenance. Page numbers are one-based.
class PolicyCitation {
  const PolicyCitation({
    required this.evidenceId,
    required this.chunkId,
    required this.pageStart,
    required this.pageEnd,
    this.text = '',
    this.excerpt = '',
    this.sourceStatus = 'unavailable',
    this.sourcePassages = const [],
    this.sourceContext = const [],
    this.sourceNote = '',
    this.preferOriginalLayout = false,
  });

  final String evidenceId;
  final String chunkId;
  final int pageStart;
  final int pageEnd;
  final String text;
  final String excerpt;
  final String sourceStatus;
  final List<PolicySourcePassage> sourcePassages;
  final List<PolicySourcePassage> sourceContext;
  final String sourceNote;
  final bool preferOriginalLayout;

  List<PolicySourcePassage> get primaryPassages =>
      sourcePassages.where((p) => !p.related).toList();
  int get navigationPage => primaryPassages.isEmpty
      ? pageStart
      : primaryPassages.map((p) => p.pageStart).reduce((a, b) => a < b ? a : b);
  int get displayPageEnd => primaryPassages.isEmpty
      ? pageEnd
      : primaryPassages.map((p) => p.pageEnd).reduce((a, b) => a > b ? a : b);

  String get pageLabel =>
      pageStart == pageEnd ? '第 $pageStart 页' : '第 $pageStart–$pageEnd 页';

  factory PolicyCitation.fromJson(Map<String, dynamic> json) => PolicyCitation(
    evidenceId: _requiredString(json, 'evidence_id'),
    chunkId: _string(json['chunk_id']),
    pageStart: _int(json['page_start']),
    pageEnd: _int(json['page_end']),
    text: _string(json['text']),
    excerpt: _string(json['excerpt']),
    sourceStatus: _string(json['source_status']),
    sourcePassages: _modelList(
      json['source_passages'],
      PolicySourcePassage.fromJson,
    ),
    sourceContext: _modelList(
      json['source_context'],
      PolicySourcePassage.fromJson,
    ),
    sourceNote: _string(json['source_note']),
  );
}

class PolicySourcePassage {
  const PolicySourcePassage({
    required this.text,
    required this.pageStart,
    required this.pageEnd,
    this.title = '',
    this.related = false,
    this.parentTitle = '',
    this.originalLayout = false,
    this.displayBlocks = const [],
  });
  final String text;
  final int pageStart;
  final int pageEnd;
  final String title;
  final bool related;
  final String parentTitle;
  final bool originalLayout;
  final List<PolicyDisplayBlock> displayBlocks;
  factory PolicySourcePassage.fromJson(Map<String, dynamic> json) =>
      PolicySourcePassage(
        text: _string(json['text']),
        pageStart: _int(json['page_start']),
        pageEnd: _int(json['page_end']),
        title: _string(json['title']),
        related: json['related'] == true,
        parentTitle: _string(json['parent_title']),
        originalLayout: json['original_layout'] == true,
        displayBlocks: _modelList(
          json['display_blocks'],
          PolicyDisplayBlock.fromJson,
        ),
      );
}

class SummaryFact {
  const SummaryFact({
    required this.status,
    this.value,
    required this.explanation,
    required this.citations,
    required this.citationIds,
  });

  /// found, not_found, unclear, or not_applicable.
  final String status;
  final String? value;
  final String explanation;
  final List<PolicyCitation> citations;
  final List<String> citationIds;

  bool get isFound => status == 'found';

  // Old summaries appended partial quotes. Move these to the full source panel
  // only when that panel has grounded source-page content for every citation.
  String get displayExplanation =>
      citations.isNotEmpty &&
          citations.every((c) => c.sourcePassages.isNotEmpty)
      ? explanation.split('适用条件（原文）：').first.trim()
      : explanation;

  factory SummaryFact.fromJson(Map<String, dynamic> json) => SummaryFact(
    status: _requiredString(json, 'status'),
    value: _nullableString(json['value']),
    explanation: _string(json['explanation']),
    citations: _modelList(json['citations'], PolicyCitation.fromJson),
    citationIds: _stringList(json['citation_ids']),
  );
}

class SummaryItem {
  const SummaryItem({
    required this.title,
    required this.summary,
    required this.conditions,
    required this.citations,
    required this.citationIds,
  });

  final String title;
  final String summary;
  final List<String> conditions;
  final List<PolicyCitation> citations;
  final List<String> citationIds;

  List<String> get displayConditions =>
      citations.isNotEmpty &&
          citations.every((c) => c.sourcePassages.isNotEmpty)
      ? conditions.where((c) => !c.startsWith('适用条件（原文）：')).toList()
      : conditions;

  factory SummaryItem.fromJson(Map<String, dynamic> json) => SummaryItem(
    title: _requiredString(json, 'title'),
    summary: _string(json['summary']),
    conditions: _stringList(json['conditions']),
    citations: _modelList(json['citations'], PolicyCitation.fromJson),
    citationIds: _stringList(json['citation_ids']),
  );
}

class AttentionItem {
  const AttentionItem({
    required this.type,
    required this.title,
    required this.explanation,
    required this.citations,
    required this.citationIds,
  });

  final String type;
  final String title;
  final String explanation;
  final List<PolicyCitation> citations;
  final List<String> citationIds;

  String get displayExplanation =>
      citations.isNotEmpty &&
          citations.every((c) => c.sourcePassages.isNotEmpty)
      ? explanation.split('适用条件（原文）：').first.trim()
      : explanation;

  factory AttentionItem.fromJson(Map<String, dynamic> json) => AttentionItem(
    type: _requiredString(json, 'type'),
    title: _requiredString(json, 'title'),
    explanation: _string(json['explanation']),
    citations: _modelList(json['citations'], PolicyCitation.fromJson),
    citationIds: _stringList(json['citation_ids']),
  );
}

class PolicyBasicInfo {
  const PolicyBasicInfo({
    required this.productName,
    required this.insurer,
    required this.insuranceType,
  });

  final SummaryFact productName;
  final SummaryFact insurer;
  final SummaryFact insuranceType;

  factory PolicyBasicInfo.fromJson(Map<String, dynamic> json) =>
      PolicyBasicInfo(
        productName: SummaryFact.fromJson(_map(json['product_name'])),
        insurer: SummaryFact.fromJson(_map(json['insurer'])),
        insuranceType: SummaryFact.fromJson(_map(json['insurance_type'])),
      );
}

class PolicyPayment {
  const PolicyPayment({
    required this.premium,
    required this.paymentPeriod,
    required this.paymentFrequency,
  });

  final SummaryFact premium;
  final SummaryFact paymentPeriod;
  final SummaryFact paymentFrequency;

  factory PolicyPayment.fromJson(Map<String, dynamic> json) => PolicyPayment(
    premium: SummaryFact.fromJson(_map(json['premium'])),
    paymentPeriod: SummaryFact.fromJson(_map(json['payment_period'])),
    paymentFrequency: SummaryFact.fromJson(_map(json['payment_frequency'])),
  );
}

class PolicyCoveragePeriods {
  const PolicyCoveragePeriods({
    required this.insurancePeriod,
    required this.waitingPeriod,
    required this.gracePeriod,
    required this.coolingOffPeriod,
  });

  final SummaryFact insurancePeriod;
  final SummaryFact waitingPeriod;
  final SummaryFact gracePeriod;
  final SummaryFact coolingOffPeriod;

  factory PolicyCoveragePeriods.fromJson(Map<String, dynamic> json) =>
      PolicyCoveragePeriods(
        insurancePeriod: SummaryFact.fromJson(_map(json['insurance_period'])),
        waitingPeriod: SummaryFact.fromJson(_map(json['waiting_period'])),
        gracePeriod: SummaryFact.fromJson(_map(json['grace_period'])),
        coolingOffPeriod: SummaryFact.fromJson(
          _map(json['cooling_off_period']),
        ),
      );
}

class PolicySurrender {
  const PolicySurrender({
    required this.rule,
    required this.cashValue,
    required this.coolingOffEffect,
  });

  final SummaryFact rule;
  final SummaryFact cashValue;
  final SummaryFact coolingOffEffect;

  factory PolicySurrender.fromJson(Map<String, dynamic> json) =>
      PolicySurrender(
        rule: SummaryFact.fromJson(_map(json['rule'])),
        cashValue: SummaryFact.fromJson(_map(json['cash_value'])),
        coolingOffEffect: SummaryFact.fromJson(
          _map(json['cooling_off_effect']),
        ),
      );
}

class PolicySummary {
  const PolicySummary({
    required this.policyId,
    required this.summarySchemaVersion,
    required this.generatedAt,
    required this.basicInfo,
    required this.payment,
    required this.coveragePeriods,
    required this.majorCoverages,
    required this.majorExclusions,
    required this.surrender,
    required this.attentionItems,
  });

  final String policyId;
  final int summarySchemaVersion;
  final DateTime? generatedAt;
  final PolicyBasicInfo basicInfo;
  final PolicyPayment payment;
  final PolicyCoveragePeriods coveragePeriods;
  final List<SummaryItem> majorCoverages;
  final List<SummaryItem> majorExclusions;
  final PolicySurrender surrender;
  final List<AttentionItem> attentionItems;

  factory PolicySummary.fromJson(Map<String, dynamic> json) => PolicySummary(
    policyId: _requiredString(json, 'policy_id'),
    summarySchemaVersion: _int(json['summary_schema_version']),
    generatedAt: _dateTime(json['generated_at']),
    basicInfo: PolicyBasicInfo.fromJson(_map(json['basic_info'])),
    payment: PolicyPayment.fromJson(_map(json['payment'])),
    coveragePeriods: PolicyCoveragePeriods.fromJson(
      _map(json['coverage_periods']),
    ),
    majorCoverages: _modelList(json['major_coverages'], SummaryItem.fromJson),
    majorExclusions: _modelList(json['major_exclusions'], SummaryItem.fromJson),
    surrender: PolicySurrender.fromJson(_map(json['surrender'])),
    attentionItems: _modelList(json['attention_items'], AttentionItem.fromJson),
  );
}

class PolicyAnswer {
  const PolicyAnswer({
    required this.policyId,
    required this.query,
    required this.answer,
    required this.insufficientEvidence,
    required this.citations,
  });

  final String policyId;
  final String query;
  final String answer;
  final bool insufficientEvidence;
  final List<PolicyCitation> citations;

  factory PolicyAnswer.fromJson(Map<String, dynamic> json) => PolicyAnswer(
    policyId: _requiredString(json, 'policy_id'),
    query: _string(json['query']),
    answer: _string(json['answer']),
    insufficientEvidence: json['insufficient_evidence'] == true,
    citations: _modelList(json['citations'], PolicyCitation.fromJson),
  );
}

class PolicyClaimResult {
  const PolicyClaimResult({
    required this.policyId,
    required this.claim,
    required this.claimType,
    required this.verdict,
    required this.reasonCodes,
    required this.explanation,
    required this.conditions,
    required this.citations,
    required this.citationIds,
  });

  final String policyId;
  final String claim;
  final String claimType;
  final String verdict;
  final List<String> reasonCodes;
  final String explanation;
  final List<String> conditions;
  final List<PolicyCitation> citations;
  final List<String> citationIds;

  factory PolicyClaimResult.fromJson(Map<String, dynamic> json) =>
      PolicyClaimResult(
        policyId: _requiredString(json, 'policy_id'),
        claim: _string(json['claim']),
        claimType: _string(json['claim_type']),
        verdict: _requiredString(json, 'verdict'),
        reasonCodes: _stringList(json['reason_codes']),
        explanation: _string(json['explanation']),
        conditions: _stringList(json['conditions']),
        citations: _modelList(json['citations'], PolicyCitation.fromJson),
        citationIds: _stringList(json['citation_ids']),
      );
}

class SourcePage {
  const SourcePage({
    required this.pageNumber,
    required this.text,
    this.layoutKind = 'unknown',
    this.displayBlocks = const [],
  });

  final int pageNumber;
  final String text;
  final String layoutKind;
  final List<PolicyDisplayBlock> displayBlocks;
  bool get requiresOriginalLayout => layoutKind != 'text';

  factory SourcePage.fromJson(Map<String, dynamic> json) => SourcePage(
    pageNumber: _int(json['page_number']),
    text: _string(json['text']),
    layoutKind: _string(json['layout_kind']).isEmpty
        ? 'unknown'
        : _string(json['layout_kind']),
    displayBlocks: _modelList(
      json['display_blocks'],
      PolicyDisplayBlock.fromJson,
    ),
  );
}

class PolicyDisplayBlock {
  const PolicyDisplayBlock({
    required this.kind,
    this.text = '',
    this.pageNumber,
    this.tableIndex,
  });
  final String kind;
  final String text;
  final int? pageNumber;
  final int? tableIndex;
  factory PolicyDisplayBlock.fromJson(Map<String, dynamic> json) =>
      PolicyDisplayBlock(
        kind: _string(json['kind']),
        text: _string(json['text']),
        pageNumber: _nullableInt(json['page_number']),
        tableIndex: _nullableInt(json['table_index']),
      );
}

class SourceDocument {
  const SourceDocument({
    required this.policyId,
    required this.pages,
    required this.pageCount,
  });

  final String policyId;
  final List<SourcePage> pages;
  final int pageCount;

  factory SourceDocument.fromJson(Map<String, dynamic> json) => SourceDocument(
    policyId: _requiredString(json, 'policy_id'),
    pages: _modelList(json['pages'], SourcePage.fromJson),
    pageCount: _int(json['page_count']),
  );
}

Map<String, dynamic> _map(Object? value) {
  if (value is! Map) throw const FormatException('Expected object');
  return Map<String, dynamic>.from(value);
}

String _string(Object? value) => value is String ? value : '';

String? _nullableString(Object? value) => value is String ? value : null;

String _requiredString(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value is! String || value.isEmpty) {
    throw FormatException('Missing $key');
  }
  return value;
}

int _int(Object? value) => value is int ? value : 0;

int? _nullableInt(Object? value) => value is int ? value : null;

DateTime? _dateTime(Object? value) {
  if (value is String) return DateTime.tryParse(value);
  // Ingestion status.json uses Unix seconds; metadata uses ISO 8601 strings.
  if (value is num && value.isFinite) {
    return DateTime.fromMillisecondsSinceEpoch(
      (value * 1000).round(),
      isUtc: true,
    );
  }
  return null;
}

List<String> _stringList(Object? value) =>
    value is List ? value.whereType<String>().toList() : <String>[];

List<T> _modelList<T>(
  Object? value,
  T Function(Map<String, dynamic>) fromJson,
) => value is List ? value.map((item) => fromJson(_map(item))).toList() : <T>[];
