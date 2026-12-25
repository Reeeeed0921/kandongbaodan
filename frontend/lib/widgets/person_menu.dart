import 'package:flutter/material.dart';

class PersonMenu extends StatelessWidget {
  const PersonMenu({
    super.key,
    required this.persons,
    required this.onSelect,
    required this.onAdd,
  });
  final List<String> persons;
  final ValueChanged<String> onSelect;
  final VoidCallback onAdd;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 230,

      constraints: const BoxConstraints(minHeight: 180, maxHeight: 350),

      padding: const EdgeInsets.all(12),

      decoration: BoxDecoration(
        color: Colors.white,

        borderRadius: BorderRadius.circular(16),

        border: Border.all(color: Colors.grey.shade300),

        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.08),

            blurRadius: 12,

            offset: const Offset(0, 4),
          ),
        ],
      ),

      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,

          children: [
            // 已添加的参保人
            for (final person in persons)
              ListTile(
                leading: const Icon(Icons.person_outline),

                title: Text(person),

                onTap: () {
                  onSelect(person);
                },
              ),

            // 添加参保人入口
            ListTile(
              leading: const Icon(Icons.add_circle_outline),

              title: const Text('添加参保人'),

              onTap: onAdd,
            ),
          ],
        ),
      ),
    );
  }
}
