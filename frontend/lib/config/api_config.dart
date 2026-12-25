class ApiConfig {
  ApiConfig._();

  /// Override when the Flutter app and API run on different hosts.
  static const String baseUrl = String.fromEnvironment(
    'KDBD_API_BASE_URL',
    defaultValue: 'http://127.0.0.1:8001',
  );
}
