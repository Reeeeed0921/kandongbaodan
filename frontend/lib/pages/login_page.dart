import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../config/app_appearance.dart';
import '../services/auth_api.dart';
import '../services/auth_session.dart';

class LoginPage extends StatefulWidget {
  const LoginPage({
    super.key,
    required this.session,
    this.changePassword = false,
  });
  final AuthSession session;
  final bool changePassword;
  @override
  State<LoginPage> createState() => _LoginPageState();
}

class _LoginPageState extends State<LoginPage> {
  final _phone = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();
  final _code = TextEditingController();
  static const _mockEnabled = bool.fromEnvironment('AUTH_MOCK_ENABLED');
  String _mode = 'login';
  bool _busy = false, _codeRequested = false;
  String? _error;
  bool get _validPhone =>
      RegExp(r'^1[3-9][0-9]{9}$').hasMatch(_phone.text.trim());

  @override
  void initState() {
    super.initState();
    if (widget.changePassword) {
      _mode = 'change';
      _phone.text = widget.session.user?.phone ?? '';
    }
  }

  @override
  void dispose() {
    _phone.dispose();
    _password.dispose();
    _confirm.dispose();
    _code.dispose();
    super.dispose();
  }

  void _switch(String mode) => setState(() {
    _mode = mode;
    _error = null;
    _codeRequested = false;
    _password.clear();
    _confirm.clear();
    _code.clear();
  });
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
      await widget.session.requestPasswordCode(_phone.text.trim(), _mode);
      if (mounted) setState(() => _codeRequested = true);
    } on AuthApiException catch (e) {
      if (mounted) setState(() => _error = e.userMessage);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _submit() async {
    if (_busy) return;
    if (!_validPhone) {
      setState(() => _error = '请输入 11 位手机号');
      return;
    }
    if (_password.text.length < 8 || _password.text.length > 128) {
      setState(() => _error = '密码长度需为 8 至 128 位');
      return;
    }
    if (_mode != 'login' &&
        (_password.text != _confirm.text ||
            !RegExp(r'^[0-9]{6}$').hasMatch(_code.text.trim()))) {
      setState(() => _error = '请填写 6 位验证码，并确认两次密码一致');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_mode == 'login') {
        await widget.session.loginWithPassword(
          _phone.text.trim(),
          _password.text,
        );
      } else {
        await widget.session.setPassword(
          _phone.text.trim(),
          _password.text,
          _code.text.trim(),
          _mode,
        );
        if (widget.changePassword && mounted) {
          Navigator.of(context).pop();
          ScaffoldMessenger.of(
            context,
          ).showSnackBar(const SnackBar(content: Text('密码已修改，其他设备已退出登录')));
        }
      }
    } on AuthApiException catch (e) {
      if (mounted) setState(() => _error = e.userMessage);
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
    } on AuthApiException catch (e) {
      if (mounted) setState(() => _error = e.userMessage);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final title = switch (_mode) {
      'register' => '注册账号',
      'reset' => '找回密码',
      'change' => '修改密码',
      _ => '密码登录',
    };
    final action = switch (_mode) {
      'register' => '注册并登录',
      'reset' => '重设密码并登录',
      'change' => '确认修改',
      _ => '登录',
    };
    InputDecoration decoration(String hint) => InputDecoration(
      hintText: hint,
      counterText: '',
      filled: true,
      fillColor: p.canvas,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
    );
    return Scaffold(
      backgroundColor: p.canvas,
      appBar: widget.changePassword ? AppBar(title: const Text('修改密码')) : null,
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 430),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(28, 48, 28, 32),
              children: [
                Text(
                  '看懂保单',
                  style: TextStyle(
                    fontSize: 24,
                    fontWeight: FontWeight.w600,
                    color: p.ink,
                  ),
                ),
                const SizedBox(height: 36),
                Text(
                  title,
                  style: TextStyle(
                    fontSize: 26,
                    fontWeight: FontWeight.w600,
                    color: p.ink,
                  ),
                ),
                const SizedBox(height: 12),
                Text('登录后，保单会保存在您的账号里。', style: TextStyle(color: p.muted)),
                const SizedBox(height: 24),
                Container(
                  padding: const EdgeInsets.all(20),
                  decoration: BoxDecoration(
                    color: p.surface,
                    borderRadius: BorderRadius.circular(18),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Text('手机号'),
                      const SizedBox(height: 8),
                      TextField(
                        controller: _phone,
                        enabled: !_busy && !widget.changePassword,
                        keyboardType: TextInputType.phone,
                        autofillHints: const [AutofillHints.telephoneNumber],
                        maxLength: 11,
                        inputFormatters: [
                          FilteringTextInputFormatter.digitsOnly,
                        ],
                        decoration: decoration('请输入手机号'),
                        onChanged: (_) {
                          if (_codeRequested)
                            setState(() => _codeRequested = false);
                        },
                      ),
                      if (_mode != 'login') ...[
                        const SizedBox(height: 14),
                        const Text('短信验证码'),
                        const SizedBox(height: 8),
                        TextField(
                          controller: _code,
                          enabled: !_busy,
                          keyboardType: TextInputType.number,
                          autofillHints: const [AutofillHints.oneTimeCode],
                          maxLength: 6,
                          inputFormatters: [
                            FilteringTextInputFormatter.digitsOnly,
                          ],
                          decoration: decoration('请输入 6 位验证码'),
                        ),
                        const SizedBox(height: 10),
                        OutlinedButton(
                          onPressed: _busy ? null : _requestCode,
                          child: Text(_codeRequested ? '重新获取验证码' : '获取验证码'),
                        ),
                        if (_codeRequested)
                          Text(
                            '验证码已发送，请查看手机短信。',
                            style: TextStyle(color: p.muted, fontSize: 13),
                          ),
                      ],
                      const SizedBox(height: 14),
                      Text(_mode == 'login' ? '密码' : '设置新密码'),
                      const SizedBox(height: 8),
                      TextField(
                        controller: _password,
                        enabled: !_busy,
                        obscureText: true,
                        enableSuggestions: false,
                        autocorrect: false,
                        maxLength: 128,
                        decoration: decoration('请输入 8 位以上密码'),
                        onSubmitted: (_) {
                          if (_mode == 'login') _submit();
                        },
                      ),
                      if (_mode != 'login') ...[
                        const SizedBox(height: 14),
                        const Text('确认密码'),
                        const SizedBox(height: 8),
                        TextField(
                          controller: _confirm,
                          enabled: !_busy,
                          obscureText: true,
                          enableSuggestions: false,
                          autocorrect: false,
                          maxLength: 128,
                          decoration: decoration('请再次输入密码'),
                          onSubmitted: (_) => _submit(),
                        ),
                      ],
                      if (_error != null) ...[
                        const SizedBox(height: 10),
                        Text(_error!, style: TextStyle(color: p.ink)),
                      ],
                      const SizedBox(height: 20),
                      FilledButton(
                        onPressed: _busy ? null : _submit,
                        style: FilledButton.styleFrom(
                          backgroundColor: p.ink,
                          foregroundColor: p.surface,
                          minimumSize: const Size.fromHeight(50),
                        ),
                        child: Text(_busy ? '请稍候…' : action),
                      ),
                      if (!widget.changePassword) ...[
                        const SizedBox(height: 8),
                        Wrap(
                          alignment: WrapAlignment.spaceBetween,
                          children: [
                            TextButton(
                              onPressed: _busy
                                  ? null
                                  : () => _switch(
                                      _mode == 'register'
                                          ? 'login'
                                          : 'register',
                                    ),
                              child: Text(
                                _mode == 'register' ? '已有账号，登录' : '注册账号',
                              ),
                            ),
                            TextButton(
                              onPressed: _busy
                                  ? null
                                  : () => _switch(
                                      _mode == 'reset' ? 'login' : 'reset',
                                    ),
                              child: Text(_mode == 'reset' ? '返回登录' : '忘记密码'),
                            ),
                          ],
                        ),
                      ],
                    ],
                  ),
                ),
                if (_mockEnabled && !widget.changePassword) ...[
                  const SizedBox(height: 20),
                  TextButton(
                    onPressed: _busy ? null : _mockLogin,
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
}
