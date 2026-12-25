import 'dart:convert';
import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../models/policy_models.dart';
import '../models/policy_answer_presentation.dart';
import '../services/policy_api.dart';
import 'policy_source_blocks.dart';

String _passageGroupTitle(PolicySourcePassage p) =>
    p.parentTitle.isEmpty ? p.title : p.parentTitle;

List<List<PolicyCitation>> _identicalSourceGroups(
  List<PolicyCitation> citations,
) {
  final groups = <List<PolicyCitation>>[];
  final indices = <String, int>{};
  List<Object> spans(List<PolicySourcePassage> passages) => [
    for (final p in passages)
      [
        p.pageStart,
        p.pageEnd,
        p.title,
        p.text,
        p.related,
        p.parentTitle,
        p.originalLayout,
      ],
  ];
  for (final citation in citations) {
    // Only collapse identical verified projections, never merely similar
    // excerpts, identical wording on different pages, or uncertain sources.
    final signature =
        citation.sourceStatus == 'located' && citation.sourcePassages.isNotEmpty
        ? jsonEncode([spans(citation.sourcePassages), citation.sourceNote])
        : null;
    final index = signature == null ? null : indices[signature];
    if (index == null) {
      if (signature != null) indices[signature] = groups.length;
      groups.add([citation]);
    } else {
      groups[index].add(citation);
    }
  }
  return groups;
}

PolicyCitation _mergedDisplayCitation(List<PolicyCitation> group) {
  final first = group.first;
  if (group.length == 1) return first;
  final context = <PolicySourcePassage>[];
  for (final c in group) {
    for (final page in c.sourceContext) {
      if (!context.any(
        (p) =>
            p.pageStart == page.pageStart &&
            p.pageEnd == page.pageEnd &&
            p.text == page.text,
      )) {
        context.add(page);
      }
    }
  }
  context.sort((a, b) => a.pageStart.compareTo(b.pageStart));
  return PolicyCitation(
    evidenceId: first.evidenceId,
    chunkId: first.chunkId,
    pageStart: first.pageStart,
    pageEnd: first.pageEnd,
    text: first.text,
    excerpt: first.excerpt,
    sourceStatus: first.sourceStatus,
    sourceNote: first.sourceNote,
    sourcePassages: first.sourcePassages,
    sourceContext: context,
  );
}

List<List<PolicySourcePassage>> _passageGroups(
  List<PolicySourcePassage> passages,
) {
  final groups = <List<PolicySourcePassage>>[];
  for (final passage in passages) {
    if (groups.isNotEmpty &&
        _passageGroupTitle(groups.last.first) == _passageGroupTitle(passage) &&
        groups.last.first.related == passage.related) {
      groups.last.add(passage);
    } else {
      groups.add([passage]);
    }
  }
  return groups;
}

class _SourcePassageGroup extends StatelessWidget {
  const _SourcePassageGroup({
    required this.passages,
    this.onOpenPage,
    this.policyId,
    this.api,
  });
  final List<PolicySourcePassage> passages;
  final ValueChanged<int>? onOpenPage;
  final String? policyId;
  final PolicyApi? api;
  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final first = passages.first;
    final groupTitle = _passageGroupTitle(first);
    final title = first.related
        ? '关联条款 · $groupTitle'
        : '合同原文 · ${groupTitle.isEmpty ? '相关页' : groupTitle}';
    final body = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final passage in passages) ...[
          if (passage.parentTitle.isNotEmpty)
            Text(
              '补充定义 · ${passage.title}',
              style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w600,
                height: 1.8,
                color: p.ink,
              ),
            ),
          Text(
            '第 ${passage.pageStart} 页',
            style: TextStyle(fontSize: 12, height: 1.8, color: p.muted),
          ),
          const SizedBox(height: 6),
          PolicySourceBlocks(
            blocks: passage.displayBlocks,
            fallbackText: passage.text,
            policyId: policyId,
            api: api,
            onOpenPage: onOpenPage,
          ),
          const SizedBox(height: 16),
        ],
      ],
    );
    if (first.related &&
        passages.fold<int>(0, (n, v) => n + v.text.length) > 1400) {
      final main = passages.where((p) => p.parentTitle.isEmpty).toList();
      final pages =
          (main.isEmpty ? passages : main)
              .map((v) => v.pageStart)
              .toSet()
              .toList()
            ..sort();
      final nested = passages.any((p) => p.parentTitle.isNotEmpty)
          ? '含补充脚注 · '
          : '';
      final pageLabel = pages.first == pages.last
          ? '第 ${pages.first} 页'
          : '第 ${pages.first}–${pages.last} 页';
      return ExpansionTile(
        tilePadding: EdgeInsets.zero,
        shape: const Border(),
        collapsedShape: const Border(),
        title: Text(
          title,
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w600,
            height: 1.6,
            color: p.ink,
          ),
        ),
        subtitle: Text(
          '$pageLabel · $nested展开完整关联原文',
          style: TextStyle(fontSize: 12, height: 1.8, color: p.muted),
        ),
        children: [body],
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          title,
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w600,
            height: 1.6,
            color: p.ink,
          ),
        ),
        body,
      ],
    );
  }
}

String policyCitationPageLabel(PolicyCitation citation) {
  final first = citation.navigationPage;
  final last = citation.displayPageEnd;
  if (first <= 0) return '页码待核对';
  if (last > first) {
    return '第 $first–$last 页';
  }
  return '第 $first 页';
}

Future<void> showPolicyEvidenceSheet(
  BuildContext context, {
  required String title,
  required List<PolicyCitation> citations,
  ValueChanged<PolicyCitation>? onOpenCitation,
  Map<String, String> relatedAnswers = const {},
  String? initialEvidenceId,
  bool isAnswer = false,
  String conclusion = '',
  String? policyId,
  PolicyApi? api,
}) => showModalBottomSheet<void>(
  context: context,
  isScrollControlled: true,
  constraints: const BoxConstraints(maxWidth: 430),
  backgroundColor: AppPalette.of(context).canvas,
  clipBehavior: Clip.antiAlias,
  shape: const RoundedRectangleBorder(
    borderRadius: BorderRadius.vertical(top: Radius.circular(28)),
  ),
  builder: (_) => _PolicyEvidenceSheet(
    title: title,
    citations: citations,
    onOpenCitation: onOpenCitation,
    relatedAnswers: relatedAnswers,
    initialEvidenceId: initialEvidenceId,
    isAnswer: isAnswer,
    conclusion: conclusion,
    policyId: policyId,
    api: api,
  ),
);

class _PolicyEvidenceSheet extends StatefulWidget {
  const _PolicyEvidenceSheet({
    required this.title,
    required this.citations,
    required this.relatedAnswers,
    required this.isAnswer,
    required this.conclusion,
    this.initialEvidenceId,
    this.onOpenCitation,
    this.policyId,
    this.api,
  });
  final String title;
  final List<PolicyCitation> citations;
  final Map<String, String> relatedAnswers;
  final String? initialEvidenceId;
  final bool isAnswer;
  final String conclusion;
  final ValueChanged<PolicyCitation>? onOpenCitation;
  final String? policyId;
  final PolicyApi? api;
  @override
  State<_PolicyEvidenceSheet> createState() => _PolicyEvidenceSheetState();
}

class _PolicyEvidenceSheetState extends State<_PolicyEvidenceSheet> {
  final _targetKey = GlobalKey();
  @override
  void initState() {
    super.initState();
    if (widget.initialEvidenceId != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final target = _targetKey.currentContext;
        if (mounted && target != null) {
          Scrollable.ensureVisible(
            target,
            duration: const Duration(milliseconds: 260),
            alignment: .25,
          );
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final groups = _identicalSourceGroups(widget.citations);
    final hasMergedSources = groups.length < widget.citations.length;
    String labelFor(PolicyCitation c) => policyEvidenceLabel(
      c.evidenceId,
      fallbackNumber: widget.citations.indexOf(c) + 1,
    );
    String answersFor(List<PolicyCitation> group) => [
      for (final c in group)
        if (widget
                .relatedAnswers[normalizedEvidenceId(c.evidenceId)]
                ?.isNotEmpty ==
            true)
          '${group.length > 1 ? '${labelFor(c)}：' : ''}'
              '${widget.relatedAnswers[normalizedEvidenceId(c.evidenceId)]}',
    ].join('\n');
    final hasMissingExcerpt = widget.citations.any(
      (c) => c.text.trim().isEmpty && c.sourcePassages.isEmpty,
    );
    return SafeArea(
      top: false,
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(context).height * .84,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 12, 20, 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Center(
                    child: Container(
                      width: 40,
                      height: 4,
                      decoration: BoxDecoration(
                        color: p.muted.withValues(alpha: .3),
                        borderRadius: BorderRadius.circular(8),
                      ),
                    ),
                  ),
                  const SizedBox(height: 17),
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          widget.title,
                          style: TextStyle(
                            fontSize: 22,
                            height: 1.4,
                            fontWeight: FontWeight.w600,
                            color: p.ink,
                          ),
                        ),
                      ),
                      IconButton(
                        tooltip: '关闭合同依据',
                        onPressed: () => Navigator.pop(context),
                        style: IconButton.styleFrom(
                          backgroundColor: p.soft.withValues(alpha: .6),
                          minimumSize: const Size(36, 36),
                          padding: const EdgeInsets.all(8),
                        ),
                        icon: Icon(
                          Icons.close_rounded,
                          size: 18,
                          color: p.muted,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    hasMergedSources
                        ? '共 ${widget.citations.length} 条引用 · ${groups.length} 处合同原文，相同原文已合并'
                        : '共 ${widget.citations.length} 条引用来源 · 按来源分别核对',
                    style: TextStyle(fontSize: 13, height: 1.6, color: p.muted),
                  ),
                ],
              ),
            ),
            Flexible(
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(20, 0, 20, 26),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (widget.conclusion.isNotEmpty) ...[
                      Text(
                        '本项结论（摘要解读）',
                        style: TextStyle(fontSize: 12, color: p.muted),
                      ),
                      const SizedBox(height: 6),
                      Text(
                        widget.conclusion,
                        style: TextStyle(
                          fontSize: 15,
                          height: 1.65,
                          color: p.ink,
                        ),
                      ),
                      const SizedBox(height: 18),
                    ],
                    if (widget.citations.isEmpty)
                      Text(
                        '当前条目没有可展示的合同引用。请以合同原文为准。',
                        style: TextStyle(color: p.muted, height: 1.6),
                      )
                    else
                      for (final group in groups) ...[
                        _EvidenceCard(
                          key:
                              group.any(
                                (c) =>
                                    normalizedEvidenceId(c.evidenceId) ==
                                    widget.initialEvidenceId,
                              )
                              ? _targetKey
                              : null,
                          citation: _mergedDisplayCitation(group),
                          policyId: widget.policyId,
                          api: widget.api,
                          collapseExcerpt: widget.isAnswer,
                          label: group.map(labelFor).join(' / '),
                          relatedAnswer: answersFor(group),
                          onOpenSource: widget.onOpenCitation == null
                              ? null
                              : (citation) {
                                  Navigator.pop(context);
                                  widget.onOpenCitation!(citation);
                                },
                          onOpen: widget.onOpenCitation == null
                              ? null
                              : () {
                                  Navigator.pop(context);
                                  widget.onOpenCitation!(group.first);
                                },
                        ),
                        if (group != groups.last) const SizedBox(height: 14),
                      ],
                    if (hasMissingExcerpt ||
                        widget.relatedAnswers.isNotEmpty) ...[
                      const SizedBox(height: 22),
                      if (hasMissingExcerpt)
                        Text(
                          '部分引用仅提供页码，打开合同可核对原文。',
                          style: TextStyle(
                            fontSize: 12,
                            height: 1.8,
                            color: p.muted,
                          ),
                        ),
                      if (widget.relatedAnswers.isNotEmpty)
                        Text(
                          '“对应回答”为内容索引，不是合同原文。',
                          style: TextStyle(
                            fontSize: 12,
                            height: 1.8,
                            color: p.muted,
                          ),
                        ),
                    ],
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _EvidenceCard extends StatelessWidget {
  const _EvidenceCard({
    super.key,
    required this.citation,
    required this.label,
    this.collapseExcerpt = false,
    this.relatedAnswer,
    this.onOpen,
    this.onOpenSource,
    this.policyId,
    this.api,
  });
  final PolicyCitation citation;
  final String label;
  final bool collapseExcerpt;
  final String? relatedAnswer;
  final VoidCallback? onOpen;
  final ValueChanged<PolicyCitation>? onOpenSource;
  final String? policyId;
  final PolicyApi? api;
  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final excerpt = citation.text.trim();
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: p.stroke.withValues(alpha: .23)),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: .015),
            blurRadius: 16,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Flexible(
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 9,
                    vertical: 4,
                  ),
                  decoration: BoxDecoration(
                    color: p.soft.withValues(alpha: .7),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(
                    label,
                    style: TextStyle(fontSize: 12, height: 1.3, color: p.ink),
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    Icon(Icons.description_outlined, size: 17, color: p.muted),
                    const SizedBox(width: 6),
                    Flexible(
                      child: Text(
                        policyCitationPageLabel(citation),
                        textAlign: TextAlign.end,
                        style: TextStyle(
                          fontSize: 14,
                          height: 1.5,
                          fontWeight: FontWeight.w500,
                          color: p.ink,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          if (relatedAnswer?.isNotEmpty == true) ...[
            const SizedBox(height: 14),
            Text(
              '对应回答',
              style: TextStyle(fontSize: 12, height: 1.5, color: p.muted),
            ),
            const SizedBox(height: 4),
            Text(
              relatedAnswer!,
              style: TextStyle(
                fontSize: 15,
                fontWeight: FontWeight.w500,
                height: 1.6,
                color: p.ink,
              ),
            ),
          ],
          if (citation.sourcePassages.isNotEmpty) ...[
            const SizedBox(height: 16),
            if (citation.sourceStatus != 'located' &&
                citation.sourceNote.isNotEmpty) ...[
              Text(
                citation.sourceNote,
                style: TextStyle(fontSize: 13, height: 1.7, color: p.ink),
              ),
              const SizedBox(height: 14),
            ],
            for (final group in _passageGroups(citation.sourcePassages))
              _SourcePassageGroup(
                passages: group,
                policyId: policyId,
                api: api,
                onOpenPage: onOpenSource == null
                    ? null
                    : (page) {
                        onOpenSource!(
                          PolicyCitation(
                            evidenceId: citation.evidenceId,
                            chunkId: citation.chunkId,
                            pageStart: page,
                            pageEnd: page,
                            preferOriginalLayout: true,
                          ),
                        );
                      },
              ),
            if (citation.sourcePassages.any((p) => p.title.startsWith('脚注')))
              Text(
                '原文中的脚注编号对应上方另列的“脚注”定义。',
                style: TextStyle(fontSize: 12, height: 1.7, color: p.muted),
              ),
            if (citation.sourceStatus == 'located' &&
                citation.sourceNote.isNotEmpty)
              Text(
                citation.sourceNote,
                style: TextStyle(fontSize: 12, height: 1.7, color: p.muted),
              ),
            if (citation.sourceContext.isNotEmpty)
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                shape: const Border(),
                collapsedShape: const Border(),
                title: Text(
                  '展开引用页上下文',
                  style: TextStyle(fontSize: 13, color: p.muted),
                ),
                children: [
                  for (final passage in citation.sourceContext)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text(
                            '第 ${passage.pageStart} 页 · 完整原文',
                            style: TextStyle(fontSize: 12, color: p.muted),
                          ),
                          const SizedBox(height: 6),
                          PolicySourceBlocks(
                            blocks: passage.displayBlocks,
                            fallbackText: passage.text,
                            policyId: policyId,
                            api: api,
                          ),
                        ],
                      ),
                    ),
                ],
              ),
          ] else if (excerpt.isNotEmpty) ...[
            const SizedBox(height: 14),
            Text(
              '当前为检索片段，未确认完整条款范围；请打开原始合同核对条件与例外。',
              style: TextStyle(fontSize: 12, height: 1.7, color: p.muted),
            ),
            if (collapseExcerpt)
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                childrenPadding: const EdgeInsets.only(bottom: 12),
                shape: const Border(),
                collapsedShape: const Border(),
                title: Text(
                  '合同原文摘录',
                  style: TextStyle(fontSize: 13, color: p.muted),
                ),
                children: [
                  SelectableText(
                    excerpt,
                    style: TextStyle(fontSize: 14, height: 1.75, color: p.ink),
                  ),
                ],
              )
            else ...[
              Text(
                '合同原文摘录',
                style: TextStyle(fontSize: 12, height: 1.5, color: p.muted),
              ),
              const SizedBox(height: 6),
              SelectableText(
                excerpt,
                style: TextStyle(fontSize: 14, height: 1.75, color: p.ink),
              ),
            ],
          ],
          if (onOpen != null) ...[
            const SizedBox(height: 16),
            TextButton(
              onPressed: onOpen,
              style: TextButton.styleFrom(
                foregroundColor: p.ink,
                backgroundColor: p.soft.withValues(alpha: .65),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(16),
                ),
              ),
              child: Row(
                children: [
                  const Icon(Icons.menu_book_outlined, size: 18),
                  const SizedBox(width: 10),
                  const Expanded(
                    child: Text(
                      '查看原始合同',
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w400,
                      ),
                    ),
                  ),
                  const Icon(Icons.arrow_forward_rounded, size: 18),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}
