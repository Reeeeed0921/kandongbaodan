import 'dart:async';
import 'package:flutter/foundation.dart';
import '../models/radar_models.dart';
import '../services/radar_api.dart';

class RadarController extends ChangeNotifier {
  RadarController(this.api);
  final RadarApi api;
  RadarOverview? overview;
  List<RadarEvent> items = [];
  List<RadarPolicyCard> policies = [];
  bool policiesLoading = false;
  String? policiesError;
  int _policiesVersion = 0;
  String tab = 'mine';
  String? eventType, nextCursor, feedError, overviewError;
  bool loading = false, loadingMore = false, overviewLoading = false;
  final Map<String, RadarUserState> states = {};
  final Set<String> pending = {};
  int _feedVersion = 0, _overviewVersion = 0, _epoch = 0;
  bool _disposed = false, _active = true;
  Timer? _poll;
  int get epoch => _epoch;
  bool current(int epoch) => !_disposed && epoch == _epoch;
  RadarUserState stateOf(RadarEvent event) =>
      states[event.id] ?? event.userState;
  void _emit() {
    if (!_disposed) notifyListeners();
  }

  Future<void> refresh() async {
    await Future.wait([
      loadOverview(),
      tab == 'mine' ? loadPolicies() : loadFeed(),
    ]);
  }

  Future<void> loadOverview() async {
    final version = ++_overviewVersion;
    final epoch = _epoch;
    overviewLoading = true;
    _emit();
    try {
      final result = await api.overview();
      if (!current(epoch) || version != _overviewVersion) return;
      final previous = overview;
      final scanFinished =
          previous?.status == 'running' &&
          const {
            'completed',
            'partial_failed',
            'failed',
          }.contains(result.status);
      final completedScanChanged =
          previous != null &&
          result.lastScannedAt != null &&
          result.lastScannedAt != previous.lastScannedAt;
      overview = result;
      overviewError = null;
      // Fetch after observing completion, superseding any pre-completion feed.
      if (scanFinished || completedScanChanged) {
        if (tab == 'mine') {
          await loadPolicies();
        } else {
          await loadFeed();
        }
      }
    } catch (error) {
      if (!current(epoch) || version != _overviewVersion) return;
      overviewError = '$error';
    } finally {
      if (current(epoch) && version == _overviewVersion) {
        overviewLoading = false;
        _schedule();
        _emit();
      }
    }
  }

  Future<void> select(String selectedTab, String? selectedType) async {
    tab = selectedTab;
    eventType = selectedType;
    if (tab == 'mine') {
      await loadPolicies();
    } else {
      await loadFeed();
    }
  }

  Future<void> loadPolicies() async {
    final version = ++_policiesVersion, epoch = _epoch;
    policiesLoading = true;
    policiesError = null;
    _emit();
    try {
      final result = await api.policies();
      if (!current(epoch) || version != _policiesVersion) return;
      policies = {
        for (final policy in result) policy.id: policy,
      }.values.toList();
    } catch (error) {
      if (current(epoch) && version == _policiesVersion) {
        policiesError = '$error';
      }
    } finally {
      if (current(epoch) && version == _policiesVersion) {
        policiesLoading = false;
        _emit();
      }
    }
  }

  Future<void> loadFeed({bool more = false}) async {
    if (more && (loading || loadingMore || nextCursor == null)) return;
    final version = ++_feedVersion;
    final epoch = _epoch;
    final cursor = more ? nextCursor : null;
    if (more) {
      loadingMore = true;
    } else {
      loading = true;
      loadingMore = false;
      nextCursor = null;
      // Preserve data on refresh, but never mix two filters.
      if (_shownTab != tab || _shownType != eventType) items = [];
      _shownTab = tab;
      _shownType = eventType;
    }
    feedError = null;
    _emit();
    try {
      final result = await api.feed(
        tab: tab,
        eventType: eventType,
        cursor: cursor,
      );
      if (!current(epoch) || version != _feedVersion) return;
      final combined = more ? [...items, ...result.items] : result.items;
      items = {for (final event in combined) event.id: event}.values.toList();
      nextCursor = result.nextCursor;
    } catch (error) {
      if (!current(epoch) || version != _feedVersion) return;
      if (more && error is RadarApiException && error.statusCode == 422) {
        // Opaque cursors are bound to the exact feed filters.
        await loadFeed();
        return;
      }
      feedError = '$error';
    } finally {
      if (current(epoch) && version == _feedVersion) {
        loading = false;
        loadingMore = false;
        _emit();
      }
    }
  }

  String? _shownTab, _shownType;

  Future<void> update(String id, {bool? isRead, bool? isSaved}) async {
    if (pending.contains(id)) return;
    final epoch = _epoch;
    pending.add(id);
    _emit();
    try {
      final result = await api.updateState(
        id,
        isRead: isRead,
        isSaved: isSaved,
      );
      if (!current(epoch)) return;
      states[id] = result;
      // Supersede any overview started before this mutation.
      await loadOverview();
    } finally {
      if (current(epoch)) {
        pending.remove(id);
        _emit();
      }
    }
  }

  void remove(String id) {
    items = items.where((e) => e.id != id).toList();
    states.remove(id);
    _emit();
  }

  void setActive(bool value) {
    final resumed = value && !_active;
    _active = value;
    if (resumed && !_disposed) {
      unawaited(refresh());
    }
    _schedule();
  }

  void _schedule() {
    _poll?.cancel();
    if (!_disposed && _active && overview?.status == 'running') {
      _poll = Timer(const Duration(seconds: 12), loadOverview);
    }
  }

  void clear() {
    _epoch++;
    _feedVersion++;
    _overviewVersion++;
    _policiesVersion++;
    policies = [];
    policiesError = null;
    policiesLoading = false;
    _poll?.cancel();
    overview = null;
    items = [];
    states.clear();
    pending.clear();
    nextCursor = null;
    feedError = null;
    overviewError = null;
    loading = false;
    loadingMore = false;
    overviewLoading = false;
    _emit();
  }

  @override
  void dispose() {
    _disposed = true;
    _poll?.cancel();
    super.dispose();
  }
}
