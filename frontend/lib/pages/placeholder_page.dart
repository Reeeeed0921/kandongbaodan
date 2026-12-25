import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

class PlaceholderPage extends StatelessWidget {
  const PlaceholderPage({super.key, required this.selectedPageIndex});
  final int selectedPageIndex;

  @override
  Widget build(BuildContext context) {
    String pageTitle = '';

    IconData pageIcon = Icons.home;

    switch (selectedPageIndex) {
      case 1:
        pageTitle = '雷达';

        pageIcon = Icons.radar;

        break;

      case 2:
        pageTitle = '社区';

        pageIcon = Icons.people_outline;

        break;

      case 3:
        pageTitle = '我的';

        pageIcon = Icons.person_outline;

        break;
    }

    return Center(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,

        children: [
          Icon(pageIcon, size: 64, color: AppPalette.of(context).muted),

          const SizedBox(height: 20),

          Text(
            pageTitle,

            style: const TextStyle(fontSize: 28, fontWeight: FontWeight.bold),
          ),

          const SizedBox(height: 12),

          Text(
            '页面正在开发中',

            style: TextStyle(fontSize: 16, color: AppPalette.of(context).muted),
          ),
        ],
      ),
    );
  }
}
