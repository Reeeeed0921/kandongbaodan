import 'package:file_picker/file_picker.dart';
import 'package:file_picker_web/file_picker_web.dart';

WebOptions fileSelectionWebOptions() => const FilePickerWebOptions(
  // Rely on the browser's actual cancel event. Embedded browsers can regain
  // focus before delivering change; the plugin's 500 ms focus timer loses files.
  cancelUploadOnWindowBlur: false,
  // Return filenames/sizes immediately so the app can show reading progress and
  // enforce its 30 MB limit before loading bytes. file_picker 13 still preloads
  // by default; remove this override when its v14 lazy-reading default ships.
  // ignore: deprecated_member_use
  withData: false,
);
