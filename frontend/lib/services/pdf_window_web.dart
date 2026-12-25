import 'dart:async';
import 'dart:js_interop';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

/// Opens synchronously during the tap so the browser does not block the popup.
class PdfWindow {
  PdfWindow() : _window = web.window.open('about:blank', '_blank');

  final web.Window? _window;

  bool get opened => _window != null;

  void show(Uint8List bytes, int page) {
    final window = _window;
    if (window == null) throw StateError('PDF window was blocked');
    final blob = web.Blob(
      <JSAny>[bytes.toJS].toJS,
      web.BlobPropertyBag(type: 'application/pdf'),
    );
    final url = web.URL.createObjectURL(blob);
    window.location.href = '$url#page=$page';
    Timer? watcher;
    Timer? fallback;
    var released = false;
    void release() {
      if (released) return;
      released = true;
      watcher?.cancel();
      fallback?.cancel();
      web.URL.revokeObjectURL(url);
    }

    watcher = Timer.periodic(const Duration(seconds: 30), (_) {
      if (window.closed) release();
    });
    fallback = Timer(const Duration(hours: 24), release);
  }

  void close() => _window?.close();
}
