import 'package:flutter/material.dart';

class PersonInfoCard extends StatelessWidget {
  const PersonInfoCard({super.key, required this.selectedPerson});
  final String? selectedPerson;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,

      height: 145,

      padding: const EdgeInsets.all(20),

      decoration: BoxDecoration(
        color: const Color(0xFFF5F6F8),

        borderRadius: BorderRadius.circular(20),
      ),

      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,

        children: [
          Text(
            '当前参保人：$selectedPerson',

            style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
          ),

          const SizedBox(height: 16),

          const Text('年龄：待完善', style: TextStyle(fontSize: 16)),

          const SizedBox(height: 8),

          const Text('参保状态：待完善', style: TextStyle(fontSize: 16)),
        ],
      ),
    );
  }
}
