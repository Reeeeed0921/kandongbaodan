import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import '../config/app_appearance.dart';
import '../models/radar_models.dart';
import '../services/radar_api.dart';

class RadarFavoritesPage extends StatefulWidget {
  const RadarFavoritesPage({super.key, required this.api});
  final RadarApi api;
  @override
  State<RadarFavoritesPage> createState() => _RadarFavoritesPageState();
}

class _RadarFavoritesPageState extends State<RadarFavoritesPage> {
  List<RadarWebArticle> _items = [];
  String? _error;
  bool _loading = true;
  final Set<String> _pending = {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final items = await widget.api.favorites();
      if (mounted) setState(() => _items = items);
    } catch (error) {
      if (mounted) setState(() => _error = '$error');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _remove(RadarWebArticle item) async {
    setState(() => _pending.add(item.url));
    try {
      await widget.api.setFavorite('', item.url, false);
      if (mounted) setState(() => _items.removeWhere((x) => x.url == item.url));
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('$error')));
      }
    } finally {
      if (mounted) setState(() => _pending.remove(item.url));
    }
  }

  Future<void> _open(RadarWebArticle item) async {
    final uri = Uri.tryParse(item.url);
    if (uri == null ||
        !['http', 'https'].contains(uri.scheme) ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty) {
      return;
    }
    try {
      if (await launchUrl(uri, mode: LaunchMode.externalApplication)) return;
    } catch (_) {
      /* Show a safe error below. */
    }
    if (mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('暂时无法打开来源')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    return Scaffold(
      backgroundColor: p.canvas,
      appBar: AppBar(title: const Text('我的收藏'), backgroundColor: p.canvas),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 430),
          child: _loading
              ? const Center(child: CircularProgressIndicator())
              : _error != null
              ? Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(_error!),
                      TextButton(onPressed: _load, child: const Text('重试')),
                    ],
                  ),
                )
              : _items.isEmpty
              ? const Center(child: Text('还没有收藏的资讯'))
              : ListView(
                  padding: const EdgeInsets.all(20),
                  children: [
                    Text(
                      '联网资讯尚未经人工核实，请结合来源与合同核对。',
                      style: TextStyle(color: p.muted),
                    ),
                    for (final item in _items)
                      Card(
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                item.title,
                                style: const TextStyle(
                                  fontSize: 17,
                                  fontWeight: FontWeight.bold,
                                ),
                              ),
                              const SizedBox(height: 8),
                              Text(
                                '${item.siteName} · ${item.publishedOn ?? '日期未提供'}',
                                style: TextStyle(color: p.muted),
                              ),
                              if (item.quote.isNotEmpty) ...[
                                const SizedBox(height: 12),
                                Text(item.quote),
                              ],
                              Wrap(
                                children: [
                                  TextButton.icon(
                                    onPressed: () => _showContent(item),
                                    icon: const Icon(Icons.article_outlined),
                                    label: const Text('查看原文'),
                                  ),
                                  TextButton.icon(
                                    onPressed: () => _open(item),
                                    icon: const Icon(Icons.open_in_new),
                                    label: const Text('打开来源'),
                                  ),
                                  TextButton.icon(
                                    onPressed: _pending.contains(item.url)
                                        ? null
                                        : () => _remove(item),
                                    icon: const Icon(
                                      Icons.bookmark_remove_outlined,
                                    ),
                                    label: const Text('取消收藏'),
                                  ),
                                ],
                              ),
                            ],
                          ),
                        ),
                      ),
                  ],
                ),
        ),
      ),
    );
  }

  void _showContent(RadarWebArticle item) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (context) => SafeArea(
        child: SizedBox(
          height: MediaQuery.sizeOf(context).height * .8,
          child: Column(
            children: [
              ListTile(
                title: const Text('来源原文'),
                trailing: IconButton(
                  onPressed: () => Navigator.pop(context),
                  icon: const Icon(Icons.close),
                ),
              ),
              Expanded(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.all(20),
                  child: SelectionArea(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          item.title,
                          style: const TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        const SizedBox(height: 16),
                        Text(item.content),
                      ],
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
