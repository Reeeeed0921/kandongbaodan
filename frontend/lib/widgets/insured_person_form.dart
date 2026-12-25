import 'package:flutter/material.dart';

import '../config/app_appearance.dart';
import '../models/policy_models.dart';

/// In-memory editing state shared with the material page when navigating back.
/// It deliberately does not persist personal information in browser storage.
class InsuredPersonDraft {
  String name = '';
  String? relationship;
  String customRelationship = '';
}

/// The user's per-policy label, separate from identities extracted from a contract.
class InsuredPersonForm extends StatefulWidget {
  const InsuredPersonForm({
    super.key,
    this.initialValue,
    this.savedPeople = const [],
    this.draft,
    this.onChanged,
  });

  final InsuredPersonInfo? initialValue;
  final List<InsuredPersonInfo> savedPeople;
  final InsuredPersonDraft? draft;
  final VoidCallback? onChanged;

  @override
  State<InsuredPersonForm> createState() => InsuredPersonFormState();
}

class InsuredPersonFormState extends State<InsuredPersonForm> {
  static const _presets = ['本人', '父亲', '母亲', '配偶', '子女'];
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _custom = TextEditingController();
  String? _relation;
  bool _missingRelation = false;

  @override
  void initState() {
    super.initState();
    final draft = widget.draft;
    if (draft == null) {
      _fill(widget.initialValue);
    } else {
      _name.text = draft.name;
      _relation = draft.relationship;
      _custom.text = draft.customRelationship;
    }
    _name.addListener(_syncDraft);
    _custom.addListener(_syncDraft);
  }

  void _syncDraft() {
    widget.draft
      ?..name = _name.text
      ..relationship = _relation
      ..customRelationship = _custom.text;
  }

  void _fill(InsuredPersonInfo? value) {
    if (value == null) return;
    _name.text = value.name;
    _relation = _presets.contains(value.relationship)
        ? value.relationship
        : '自定义';
    _custom.text = _relation == '自定义' ? value.relationship : '';
    _missingRelation = false;
    _syncDraft();
  }

  InsuredPersonInfo? validateAndRead() {
    setState(() => _missingRelation = _relation == null);
    final valid = _form.currentState!.validate();
    if (!valid || _missingRelation) return null;
    return InsuredPersonInfo(
      name: _name.text.trim(),
      relationship: _relation == '自定义' ? _custom.text.trim() : _relation!,
    );
  }

  @override
  void dispose() {
    _name.dispose();
    _custom.dispose();
    super.dispose();
  }

  Future<void> _chooseSaved() async {
    final chosen = await showModalBottomSheet<InsuredPersonInfo>(
      context: context,
      constraints: const BoxConstraints(maxWidth: 430),
      isScrollControlled: true,
      builder: (context) => SafeArea(
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(context).height * .6,
          ),
          child: ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.all(20),
            children: [
              const Text(
                '选择已保存的人',
                style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 12),
              for (final person in widget.savedPeople)
                ListTile(
                  leading: const Icon(Icons.person_outline),
                  title: Text(person.name),
                  subtitle: Text(person.relationship),
                  onTap: () => Navigator.pop(context, person),
                ),
            ],
          ),
        ),
      ),
    );
    if (mounted && chosen != null) {
      setState(() => _fill(chosen));
      widget.onChanged?.call();
    }
  }

  String? _validate(String? value, String label, int maxLength) {
    final text = value?.trim() ?? '';
    if (text.isEmpty) return '请填写$label';
    if (text.characters.length > maxLength) return '$label不能超过 $maxLength 字';
    if (RegExp(r'[\x00-\x1f\x7f]').hasMatch(text)) return '$label不能包含换行或控制字符';
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final palette = AppPalette.of(context);
    final selectedColor = palette.ink;
    InputDecoration decoration(String hint) => InputDecoration(
      hintText: hint,
      filled: true,
      fillColor: palette.canvas,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(16)),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(16),
        borderSide: BorderSide(color: palette.stroke),
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
      counterText: '',
    );
    return Form(
      key: _form,
      onChanged: widget.onChanged,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            '这份保单保给谁',
            style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700),
          ),
          if (widget.savedPeople.isNotEmpty)
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: _chooseSaved,
                icon: const Icon(Icons.person_outline, size: 18),
                label: const Text('选择已保存的人'),
              ),
            ),
          const SizedBox(height: 16),
          const Text('被保险人姓名'),
          const SizedBox(height: 8),
          TextFormField(
            key: const ValueKey('insured-name'),
            controller: _name,
            decoration: decoration('请输入被保险人姓名'),
            maxLength: 50,
            textInputAction: TextInputAction.next,
            autovalidateMode: AutovalidateMode.onUserInteraction,
            validator: (value) => _validate(value, '被保险人姓名', 50),
          ),
          const SizedBox(height: 20),
          const Text('与我的关系'),
          const SizedBox(height: 10),
          LayoutBuilder(
            builder: (context, constraints) {
              final width = (constraints.maxWidth - 16) / 3;
              return Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final relation in [..._presets, '自定义'])
                    SizedBox(
                      width: width,
                      child: OutlinedButton(
                        key: ValueKey('relation-$relation'),
                        onPressed: () => setState(() {
                          _relation = relation;
                          _missingRelation = false;
                          _syncDraft();
                          widget.onChanged?.call();
                        }),
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size(0, 48),
                          padding: const EdgeInsets.symmetric(horizontal: 5),
                          foregroundColor: _relation == relation
                              ? selectedColor
                              : palette.ink,
                          backgroundColor: _relation == relation
                              ? selectedColor.withValues(alpha: .09)
                              : palette.canvas,
                          side: BorderSide(
                            color: _relation == relation
                                ? selectedColor
                                : palette.stroke,
                          ),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(16),
                          ),
                        ),
                        child: Row(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            Flexible(child: Text(relation)),
                            if (_relation == relation) ...[
                              const SizedBox(width: 4),
                              const Icon(Icons.check_circle, size: 16),
                            ],
                          ],
                        ),
                      ),
                    ),
                ],
              );
            },
          ),
          if (_missingRelation)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '请选择与您的关系',
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            ),
          if (_relation == '自定义') ...[
            const SizedBox(height: 18),
            const Text('自定义关系'),
            const SizedBox(height: 8),
            TextFormField(
              key: const ValueKey('insured-custom-relationship'),
              controller: _custom,
              decoration: decoration('例如：舅舅、朋友、监护人'),
              maxLength: 20,
              textInputAction: TextInputAction.done,
              autovalidateMode: AutovalidateMode.onUserInteraction,
              validator: (value) => _validate(value, '自定义关系', 20),
            ),
          ],
          const SizedBox(height: 16),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: palette.soft,
              borderRadius: BorderRadius.circular(14),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(Icons.info_outline, size: 18, color: palette.muted),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '填写被保险人，而非投保人或受益人。',
                    style: TextStyle(
                      fontSize: 13,
                      height: 1.5,
                      color: palette.muted,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
