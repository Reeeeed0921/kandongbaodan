import 'package:flutter/material.dart';

import '../widgets/glass_bottom_navigation.dart';
import '../widgets/dock_symbols.dart';

/// Stable ids route to pages independently of order.
/// Add/remove/reorder items or edit icons/labels here without changing glass.
/// Add a matching id branch in MyHomePage when implementing a new destination.
const appDockItems = <GlassDockItem>[
  GlassDockItem(
    id: 'analysis',
    icon: Icons.analytics_outlined,
    symbol: DockSymbol.analysis,
    label: '分析',
  ),
  GlassDockItem(
    id: 'radar',
    icon: Icons.radar,
    symbol: DockSymbol.radar,
    label: '雷达',
  ),
  GlassDockItem(
    id: 'account',
    icon: Icons.person_outline,
    symbol: DockSymbol.account,
    label: '我的',
  ),
];
