import 'package:flutter/material.dart';

import '../config/app_appearance.dart';
import '../models/policy_models.dart';
import '../services/policy_api.dart';
import 'insured_person_form.dart';

List<InsuredPersonInfo> savedInsuredPeople(List<PolicyRecord> policies) {
  final seen = <String>{};
  return [
    for (final policy in policies)
      if (policy.insuredPerson case final person?)
        if (seen.add('${person.name}\u0000${person.relationship}')) person,
  ];
}

class PolicyInsuredPersonTag extends StatelessWidget {
  const PolicyInsuredPersonTag({super.key, this.person, this.onPressed});
  final InsuredPersonInfo? person;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    final palette = AppPalette.of(context);
    final color = palette.muted;
    final label = person?.label ?? '待补充归属';
    final child = Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Flexible(
          child: Text(
            label,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 12, height: 1.5, color: color),
          ),
        ),
        if (onPressed != null) ...[
          const SizedBox(width: 3),
          Icon(Icons.chevron_right, size: 16, color: color),
        ],
      ],
    );
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        container: true,
        label: '保单归属：$label${onPressed != null ? '，修改归属' : ''}',
        button: onPressed != null,
        excludeSemantics: true,
        child: Material(
          color: color.withValues(alpha: .08),
          borderRadius: BorderRadius.circular(14),
          child: InkWell(
            borderRadius: BorderRadius.circular(14),
            onTap: onPressed,
            child: Padding(
              padding: EdgeInsets.symmetric(
                horizontal: 10,
                vertical: onPressed == null ? 4 : 10,
              ),
              child: child,
            ),
          ),
        ),
      ),
    );
  }
}

Future<InsuredPersonInfo?> editPolicyInsuredPerson(
  BuildContext context, {
  required String policyId,
  required PolicyApi api,
  InsuredPersonInfo? initialValue,
}) => showModalBottomSheet<InsuredPersonInfo>(
  context: context,
  isScrollControlled: true,
  useSafeArea: true,
  constraints: const BoxConstraints(maxWidth: 430),
  builder: (_) => _InsuredPersonEditor(
    policyId: policyId,
    api: api,
    initialValue: initialValue,
  ),
);

class _InsuredPersonEditor extends StatefulWidget {
  const _InsuredPersonEditor({
    required this.policyId,
    required this.api,
    this.initialValue,
  });
  final String policyId;
  final PolicyApi api;
  final InsuredPersonInfo? initialValue;

  @override
  State<_InsuredPersonEditor> createState() => _InsuredPersonEditorState();
}

class _InsuredPersonEditorState extends State<_InsuredPersonEditor> {
  final _form = GlobalKey<InsuredPersonFormState>();
  bool _saving = false;
  String? _error;

  Future<void> _save() async {
    final person = _form.currentState!.validateAndRead();
    if (person == null || _saving) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final saved = await widget.api.updateInsuredPerson(
        widget.policyId,
        person,
      );
      if (mounted) Navigator.pop(context, saved);
    } on PolicyApiException catch (error) {
      if (mounted) setState(() => _error = error.userMessage);
    } catch (_) {
      if (mounted) setState(() => _error = '归属保存失败，请稍后重试');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
    canPop: !_saving,
    child: SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(
        20,
        24,
        20,
        24 + MediaQuery.viewInsetsOf(context).bottom,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            '补充或修改保单归属',
            style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 8),
          const Text(
            '这里保存你补充的归属信息，合同原文中的身份信息保持原样。',
            style: TextStyle(fontSize: 13, height: 1.5),
          ),
          const SizedBox(height: 20),
          AbsorbPointer(
            absorbing: _saving,
            child: InsuredPersonForm(
              key: _form,
              initialValue: widget.initialValue,
            ),
          ),
          if (_error != null) ...[
            const SizedBox(height: 12),
            Text(
              _error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ],
          const SizedBox(height: 20),
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: _saving ? null : _save,
              child: Text(_saving ? '正在保存…' : '保存归属'),
            ),
          ),
        ],
      ),
    ),
  );
}
