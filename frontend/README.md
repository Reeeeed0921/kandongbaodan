# 看懂保单 · 前端

Flutter Web 客户端，连接同级 `backend/` 的 FastAPI 服务。前端包含登录、保单上传与处理进度、摘要、合同原文、问答与历史记录、受保人管理和雷达页面。实际可用能力取决于后端配置与接口响应。

## 直接运行交接版本

回到项目根目录，首次使用双击 `首次安装.command`，安装完成后双击 `启动看懂保单.command`。也可以先运行 `检查运行环境.command` 或 `检查真实模型.command` 检查本机环境。

启动器使用项目自带的运行环境，并提供以下本机地址：

- 前端：<http://127.0.0.1:8080/>
- 后端接口文档：<http://127.0.0.1:8001/docs>
- 后端健康检查：<http://127.0.0.1:8001/health>

根目录启动器直接提供本目录现有的 `build/web/` 网页，不要求安装 Flutter。首次可选择测试账号登录；模型、密钥等配置见项目根目录的运行说明。请保持启动终端打开，按 `Ctrl+C` 停止该启动器创建的服务。

## 前端开发

修改源码时需要 Flutter，Dart SDK 版本须满足 `pubspec.yaml` 的 `>=3.12.0 <4.0.0` 约束。在本目录执行：

```bash
flutter pub get --enforce-lockfile
flutter test
flutter run -d chrome --web-hostname 127.0.0.1 --web-port 8080 --dart-define=KDBD_API_BASE_URL=http://127.0.0.1:8001 --dart-define=AUTH_MOCK_ENABLED=true
```

交接锁文件还受 Flutter SDK 固定依赖版本约束。本次整理中，本机 Flutter 3.44.9 / Dart 3.12.2 无法原样解析该锁文件；在临时副本中适配依赖后，139 项测试通过，1 项需要外部摘要样本的测试跳过。原项目的 `pubspec.yaml` 与 `pubspec.lock` 保持原样；本次支付流程更新已重新构建网页。遇到相同解析提示时，可使用与交接依赖匹配的 Flutter，或在独立副本中评估依赖更新。

开发预览前需启动后端。若根目录启动器已占用 8080，可将上面的 `--web-port` 改为另一个空闲端口；使用非默认来源时，同时检查后端 CORS 配置。

`lib/config/api_config.dart` 中 API 默认地址为 `http://127.0.0.1:8001`。`KDBD_API_BASE_URL` 是 Flutter 编译参数，应填写 API 服务根地址，前端会自行拼接接口路径。修改该参数后需重新运行或构建前端；修改启动器环境变量不会改变已有网页产物的 API 地址。

需要更新发布网页时，在确认源码与后端匹配后执行：

```bash
flutter build web --release --dart-define=KDBD_API_BASE_URL=http://127.0.0.1:8001 --dart-define=AUTH_MOCK_ENABLED=true
```

此命令会替换 `build/web/`。仅整理目录或检查项目时，无需重新构建交接网页。

## 目录约定

| 路径 | 用途 |
| --- | --- |
| `lib/pages/` | 页面与流程 |
| `lib/widgets/` | 可复用界面组件 |
| `lib/models/` | 接口数据与展示模型 |
| `lib/services/` | API、登录会话及平台适配 |
| `lib/controllers/` | 页面状态协调 |
| `lib/config/`、`lib/background/` | 地址、导航、外观与背景 |
| `assets/`、`web/` | 图片、字体与 Web 入口 |
| `test/`、`tool/` | 自动化测试与本地预览工具 |
| `build/web/` | 交接版本的预构建网页 |
| `serve_web.py` | 为预构建网页提供本地服务 |

前端说明与变更记录统一放在 [docs/frontend/](../docs/frontend/README.md)。布局检查见 [本地布局预览](../docs/frontend/layout-preview.md)。旧版说明、界面修改前快照和历史测试日志保存在 `docs/archive/`，只作为历史记录。

## 上传后的付款流程

确认材料与被保险人后先上传保单，上传成功后显示付款页面。付款确认前不会启动识别、检索或摘要生成；可选择稍后支付，从首页或“我的”中的待付款保单继续。

金额、商品及支付环境均由服务器提供。沙箱页面明确标记“仅使用沙箱资金，不会真实扣款”；支付未配置或没有价格时无法发起付款。收银台在新窗口打开，完成后返回原保单页面点击“已付款，查询结果”。前端只依据服务器确认的分析权限开始分析，不依据支付宝回跳页面的显示发放权限。

付款已确认但分析启动暂时失败时，只重试开始分析，不再次发起收款。本地交付网页使用 `AUTH_MOCK_ENABLED=true` 保留测试账号入口；生产构建应移除此测试参数。
