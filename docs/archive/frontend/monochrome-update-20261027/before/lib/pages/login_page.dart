import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../services/auth_api.dart';
import '../services/auth_session.dart';

class LoginPage extends StatefulWidget {
  const LoginPage({super.key, required this.session});

  final AuthSession session;

  @override
  State<LoginPage> createState() => _LoginPageState();
}

class _LoginPageState extends State<LoginPage> {
  static const _canvas = Color(0xFFF4F2EC);
  static const _paper = Color(0xFFFBFAF6);
  static const _ink = Color(0xFF20221F);
  static const _bodyInk = Color(0xFF41433F);
  static const _mutedInk = Color(0xFF7B7D77);
  static const _brand = Color(0xFF3E617C);
  static const _mockEnabled = bool.fromEnvironment('AUTH_MOCK_ENABLED');

  final _phone = TextEditingController();
  final _code = TextEditingController();
  bool _busy = false;
  bool _codeRequested = false;
  String? _error;

  @override
  void dispose() {
    _phone.dispose();
    _code.dispose();
    super.dispose();
  }

  bool get _validPhone => RegExp(r'^1[3-9]\d{9}$').hasMatch(_phone.text.trim());

  Future<void> _requestCode() async {
    if (_busy) return;
    if (!_validPhone) {
      setState(() => _error = '请输入 11 位手机号');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.session.requestCode(_phone.text.trim());
      if (mounted) setState(() => _codeRequested = true);
    } on AuthApiException catch (error) {
      if (mounted) setState(() => _error = error.userMessage);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _verifyCode() async {
    if (_busy) return;
    if (!_validPhone || !RegExp(r'^\d{6}$').hasMatch(_code.text.trim())) {
      setState(() => _error = '请填写手机号和 6 位验证码');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.session.loginWithCode(_phone.text.trim(), _code.text.trim());
    } on AuthApiException catch (error) {
      if (mounted) setState(() => _error = error.userMessage);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _mockLogin() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.session.loginMock();
    } on AuthApiException catch (error) {
      if (mounted) setState(() => _error = error.userMessage);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: _canvas,
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 430),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(28, 64, 28, 32),
              children: [
                const Text(
                  '看懂保单',
                  style: TextStyle(
                    fontSize: 24,
                    fontWeight: FontWeight.w600,
                    color: _ink,
                  ),
                ),
                const SizedBox(height: 48),
                const Text(
                  '用手机号登录',
                  style: TextStyle(
                    fontSize: 26,
                    fontWeight: FontWeight.w600,
                    color: _ink,
                  ),
                ),
                const SizedBox(height: 12),
                const Text(
                  '登录后，保单会保存在您的账号里。',
                  style: TextStyle(fontSize: 15, height: 1.6, color: _bodyInk),
                ),
                const SizedBox(height: 30),
                Container(
                  padding: const EdgeInsets.all(20),
                  decoration: BoxDecoration(
                    color: _paper,
                    borderRadius: BorderRadius.circular(18),
                    border: Border.all(color: _ink.withValues(alpha: 0.08)),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Text(
                        '手机号',
                        style: TextStyle(color: _ink, fontSize: 15),
                      ),
                      const SizedBox(height: 8),
                      TextField(
                        controller: _phone,
                        enabled: !_busy,
                        keyboardType: TextInputType.phone,
                        textInputAction: TextInputAction.next,
                        autofillHints: const [AutofillHints.telephoneNumber],
                        maxLength: 11,
                        inputFormatters: [
                          FilteringTextInputFormatter.digitsOnly,
                        ],
                        decoration: _inputDecoration('请输入手机号'),
                        onChanged: (_) {
                          if (_codeRequested) {
                            setState(() => _codeRequested = false);
                          }
                        },
                      ),
                      const SizedBox(height: 14),
                      const Text(
                        '验证码',
                        style: TextStyle(color: _ink, fontSize: 15),
                      ),
                      const SizedBox(height: 8),
                      TextField(
                        controller: _code,
                        enabled: !_busy,
                        keyboardType: TextInputType.number,
                        textInputAction: TextInputAction.done,
                        autofillHints: const [AutofillHints.oneTimeCode],
                        maxLength: 6,
                        inputFormatters: [
                          FilteringTextInputFormatter.digitsOnly,
                        ],
                        decoration: _inputDecoration('请输入 6 位验证码'),
                        onSubmitted: (_) => _verifyCode(),
                      ),
                      if (_error != null) ...[
                        const SizedBox(height: 8),
                        Text(
                          _error!,
                          style: const TextStyle(color: Color(0xFFA85548)),
                        ),
                      ],
                      if (_codeRequested) ...[
                        const SizedBox(height: 8),
                        const Text(
                          '验证码已发送，请查看手机短信。',
                          style: TextStyle(color: _mutedInk, fontSize: 13),
                        ),
                      ],
                      const SizedBox(height: 20),
                      OutlinedButton(
                        onPressed: _busy ? null : _requestCode,
                        style: OutlinedButton.styleFrom(
                          foregroundColor: _brand,
                          side: const BorderSide(color: _brand),
                          minimumSize: const Size.fromHeight(48),
                        ),
                        child: Text(_codeRequested ? '重新获取验证码' : '获取验证码'),
                      ),
                      const SizedBox(height: 12),
                      FilledButton(
                        onPressed: _busy ? null : _verifyCode,
                        style: FilledButton.styleFrom(
                          backgroundColor: _brand,
                          foregroundColor: _paper,
                          minimumSize: const Size.fromHeight(50),
                        ),
                        child: _busy
                            ? const SizedBox(
                                width: 20,
                                height: 20,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                  color: _paper,
                                ),
                              )
                            : const Text('登录'),
                      ),
                    ],
                  ),
                ),
                if (_mockEnabled) ...[
                  const SizedBox(height: 20),
                  TextButton(
                    onPressed: _busy ? null : _mockLogin,
                    style: TextButton.styleFrom(
                      foregroundColor: _brand,
                      minimumSize: const Size.fromHeight(48),
                    ),
                    child: const Text('测试账号一键登录'),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }

  InputDecoration _inputDecoration(String hint) => InputDecoration(
    hintText: hint,
    hintStyle: const TextStyle(color: _mutedInk),
    counterText: '',
    filled: true,
    fillColor: _canvas,
    contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 16),
    enabledBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(10),
      borderSide: BorderSide(color: _ink.withValues(alpha: 0.12)),
    ),
    focusedBorder: OutlineInputBorder(
      borderRadius: BorderRadius.circular(10),
      borderSide: const BorderSide(color: _brand, width: 1.5),
    ),
  );
}
