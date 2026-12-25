import 'package:flutter/material.dart';

import '../config/app_appearance.dart';
import '../models/policy_models.dart';
import '../widgets/glass_back_button.dart';
import '../widgets/insured_person_form.dart';
import '../widgets/policy_upload_materials.dart';

class ConfirmedPolicyUpload {
  const ConfirmedPolicyUpload(this.attachments, this.insuredPerson);
  final List<UploadAttachment> attachments;
  final InsuredPersonInfo insuredPerson;
}

class PolicyUploadConfirmPage extends StatefulWidget {
  const PolicyUploadConfirmPage({
    super.key,
    required this.attachments,
    this.savedPeople = const [],
    this.personDraft,
    this.onAttachmentsChanged,
  });
  final List<UploadAttachment> attachments;
  final List<InsuredPersonInfo> savedPeople;
  final InsuredPersonDraft? personDraft;
  final ValueChanged<List<UploadAttachment>>? onAttachmentsChanged;

  @override
  State<PolicyUploadConfirmPage> createState() =>
      _PolicyUploadConfirmPageState();
}

class _PolicyUploadConfirmPageState extends State<PolicyUploadConfirmPage> {
  final _form = GlobalKey<InsuredPersonFormState>();
  late final _attachments = [...widget.attachments];
  late final _personDraft = widget.personDraft ?? InsuredPersonDraft();
  bool _submitting = false;
  bool _showMissingInfo = false;

  void _confirm() {
    if (_submitting) return;
    final person = _form.currentState?.validateAndRead();
    if (person == null || _attachments.isEmpty) {
      setState(() => _showMissingInfo = true);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final target = _form.currentContext;
        if (mounted && target != null) {
          Scrollable.ensureVisible(
            target,
            alignment: .05,
            duration: const Duration(milliseconds: 250),
          );
        }
      });
      return;
    }
    setState(() {
      _submitting = true;
      _showMissingInfo = false;
    });
    FocusScope.of(context).unfocus();
    Navigator.pop(
      context,
      ConfirmedPolicyUpload(List.unmodifiable(_attachments), person),
    );
  }

  void _removeAttachment(int index) {
    setState(() => _attachments.removeAt(index));
    widget.onAttachmentsChanged?.call(List.unmodifiable(_attachments));
  }

  @override
  Widget build(BuildContext context) {
    final palette = AppPalette.of(context);
    Widget card(Widget child) => Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: palette.surface,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: palette.stroke.withValues(alpha: .6)),
      ),
      child: child,
    );
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: palette.canvas,
          appBar: AppBar(
            title: const Text(
              '确认保单信息',
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700),
            ),
            backgroundColor: palette.canvas,
            surfaceTintColor: Colors.transparent,
            leadingWidth: 72,
            leading: Padding(
              padding: const EdgeInsets.only(left: 12),
              child: Center(
                child: GlassBackButton(onPressed: () => Navigator.pop(context)),
              ),
            ),
          ),
          body: SafeArea(
            child: Column(
              children: [
                Expanded(
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(20, 12, 20, 24),
                    keyboardDismissBehavior:
                        ScrollViewKeyboardDismissBehavior.onDrag,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        const PolicyUploadSteps(current: 1),
                        const SizedBox(height: 18),
                        Text(
                          '上传前，确认这份保单保给谁',
                          style: TextStyle(color: palette.muted, height: 1.5),
                        ),
                        const SizedBox(height: 18),
                        card(
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                '已选择的材料 · ${_attachments.length} 个文件',
                                style: const TextStyle(
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              const SizedBox(height: 10),
                              if (_attachments.isEmpty)
                                Text(
                                  '材料清单为空，请返回继续添加。',
                                  style: TextStyle(color: palette.muted),
                                )
                              else
                                PolicyUploadMaterials(
                                  attachments: _attachments,
                                  onRemove: _submitting
                                      ? null
                                      : _removeAttachment,
                                ),
                              const SizedBox(height: 8),
                              TextButton.icon(
                                key: const ValueKey(
                                  'continue-adding-materials',
                                ),
                                onPressed: _submitting
                                    ? null
                                    : () => Navigator.pop(context),
                                icon: const Icon(Icons.add_rounded, size: 18),
                                label: const Text('返回继续添加材料'),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 16),
                        card(
                          InsuredPersonForm(
                            key: _form,
                            savedPeople: widget.savedPeople,
                            draft: _personDraft,
                            onChanged: () {
                              if (_showMissingInfo) {
                                setState(() => _showMissingInfo = false);
                              }
                            },
                          ),
                        ),
                        const SizedBox(height: 16),
                        Text(
                          '请核对文件清单与被保险人信息。本次材料将按清单顺序合并为一份保单，只提交一次。不同保单请分别上传。',
                          style: TextStyle(
                            fontSize: 13,
                            height: 1.6,
                            color: palette.muted,
                          ),
                        ),
                        const SizedBox(height: 18),
                      ],
                    ),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 8, 20, 12),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      if (_showMissingInfo)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 12),
                          child: Semantics(
                            liveRegion: true,
                            child: Text(
                              '请补全上方的姓名与关系。',
                              style: TextStyle(
                                color: palette.ink,
                                fontWeight: FontWeight.w600,
                                height: 1.5,
                              ),
                            ),
                          ),
                        ),
                      FilledButton(
                        key: const ValueKey('confirm-policy-upload'),
                        onPressed: _submitting || _attachments.isEmpty
                            ? null
                            : _confirm,
                        style: FilledButton.styleFrom(
                          minimumSize: const Size.fromHeight(52),
                          backgroundColor: palette.ink,
                          foregroundColor: palette.inverse,
                          shape: const StadiumBorder(),
                        ),
                        child: const Text('确认并上传'),
                      ),
                      const SizedBox(height: 10),
                      Text(
                        '确认后统一上传；付款确认后开始分析。归属可在保单详情中修改。',
                        textAlign: TextAlign.center,
                        style: TextStyle(fontSize: 12, color: palette.muted),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
