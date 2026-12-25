import 'package:flutter/material.dart';

import '../config/app_appearance.dart';
import '../models/policy_models.dart';

String materialSize(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
}

/// The same ordered list is shown before and after confirming ownership.
class PolicyUploadMaterials extends StatelessWidget {
  const PolicyUploadMaterials({
    super.key,
    required this.attachments,
    this.onRemove,
  });

  final List<UploadAttachment> attachments;
  final ValueChanged<int>? onRemove;

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    return Column(
      children: [
        for (var index = 0; index < attachments.length; index++)
          Padding(
            key: ObjectKey(attachments[index]),
            padding: EdgeInsets.only(top: index == 0 ? 0 : 8),
            child: Container(
              padding: const EdgeInsets.fromLTRB(10, 10, 4, 10),
              decoration: BoxDecoration(
                color: p.canvas,
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: p.stroke.withValues(alpha: .6)),
              ),
              child: Row(
                children: [
                  SizedBox(
                    width: 44,
                    height: 48,
                    child:
                        attachments[index].name.toLowerCase().endsWith('.pdf')
                        ? Icon(Icons.picture_as_pdf_outlined, color: p.ink)
                        : ClipRRect(
                            borderRadius: BorderRadius.circular(8),
                            child: Image.memory(
                              attachments[index].bytes,
                              fit: BoxFit.cover,
                              cacheWidth: 144,
                              excludeFromSemantics: true,
                              errorBuilder: (_, _, _) => Icon(
                                Icons.image_not_supported_outlined,
                                color: p.muted,
                              ),
                            ),
                          ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          attachments[index].name,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: p.ink,
                            fontSize: 14,
                            height: 1.4,
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          '${index + 1} · ${materialSize(attachments[index].bytes.length)}',
                          style: TextStyle(color: p.muted, fontSize: 12),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: '移除 ${attachments[index].name}',
                    onPressed: onRemove == null ? null : () => onRemove!(index),
                    icon: const Icon(Icons.close_rounded, size: 20),
                    color: p.muted,
                  ),
                ],
              ),
            ),
          ),
      ],
    );
  }
}

class PolicyUploadSteps extends StatelessWidget {
  const PolicyUploadSteps({super.key, required this.current});
  final int current;

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    return Wrap(
      spacing: 12,
      runSpacing: 8,
      children: [
        for (final (index, label) in const [
          '添加材料',
          '确认归属',
          '上传保单',
          '支付分析',
        ].indexed)
          Text(
            '${index + 1} $label',
            style: TextStyle(
              color: index == current ? p.ink : p.muted,
              fontSize: 12,
              fontWeight: index == current ? FontWeight.w700 : FontWeight.w400,
            ),
          ),
      ],
    );
  }
}
