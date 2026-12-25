# 看懂保单 · Flutter Web 前端

本项目是连接同级 `kandongbaodan_backend` 的 Flutter Web 客户端。前端已接入保单上传、处理状态、体检摘要、合同问答、销售说法核对、原始合同和保单列表等后端接口。实际分析结果取决于本地后端及其 OCR、索引和模型配置；这里不表示已完成实时模型联调。

## 本地启动

准备好 Flutter，以及后端使用的 Conda 环境 `kandongbaodan`。推荐在本目录双击 [启动前后端.command](启动前后端.command)，或从终端运行：

```bash
./启动前后端.command
```

脚本默认将后端绑定到 `127.0.0.1:8001`、前端绑定到 `127.0.0.1:8080`，并自动把前端 API 地址指向 8001。当前本机 8000 端口由其他项目使用。脚本会先检查 Flutter、`kandongbaodan` 环境中的 Python 和两个端口；端口已占用时只提示，不会结束已有进程。退出时只清理脚本自身启动的进程。可用环境变量改端口：

```bash
KDBD_BACKEND_PORT=8010 KDBD_FRONTEND_PORT=8081 ./启动前后端.command
```

脚本默认使用 `/opt/anaconda3/envs/kandongbaodan/bin/python`；如 Conda 安装在别处，可设置 `KDBD_BACKEND_PYTHON` 指向该环境的 Python。脚本继承现有环境变量，不读取、打印或保存密钥。即使尚未配置分析所需密钥，也能打开界面；问答和摘要分析需先配置后端环境。

也可以手动打开两个终端，均从本前端目录开始。

终端 1：启动后端。

```bash
cd ../kandongbaodan_backend
conda activate kandongbaodan
uvicorn app.main:app --host 127.0.0.1 --port 8001
```

可访问 `http://127.0.0.1:8001/health` 检查服务是否启动。

终端 2：启动前端。

```bash
flutter pub get
flutter run -d chrome --web-hostname 127.0.0.1 --web-port 8080 --dart-define=KDBD_API_BASE_URL=http://127.0.0.1:8001
```

若不使用启动脚本，代码中的 `KDBD_API_BASE_URL` 默认值仍是 `http://127.0.0.1:8000`，因此手动使用 8001 端口时必须保留上面的 `--dart-define`。它应填写 API 服务的根地址，前端会拼接 `/api/v1/policies`。如浏览器与后端不在同一台机器上，请改成浏览器可访问的地址，并同步配置后端 CORS。

## 当前使用方式

- **一份保单**可按页面顺序添加 1–9 个附件，支持 PDF、JPEG/JPG、PNG、WebP；附件合计不超过 30 MB。后端按所选顺序合并为一份 PDF，合并后的 PDF 也受 30 MB 上限约束。请勿把不同保单放在同一次上传中；不同保单应分别上传。
- 上传后可查看处理进度，完成后查看基于合同的摘要、原文页码和合同内容，也可针对该保单提问或核对销售说法。摘要中“未找到”“不明确”“不适用”会按后端状态展示，不补造保费或保障数值。
- 当前没有账号体系和按用户授权的数据隔离，也没有个人画像深度分析、会员权益或付费解锁能力。相关演示流程不属于已接通的实际保单流程。

## 上线前

目前的保单列表和文档接口尚未按用户身份隔离。生产部署前需在服务端加入身份认证、逐保单授权与数据隔离，并将 CORS 配置为明确的前端来源白名单；不要直接公开当前本地开发配置。

## iPhone 布局对比预览

本地 UI 预览可显式启用完整设备逻辑视口：

```bash
flutter run -d web-server --web-hostname 127.0.0.1 --web-port 8092 --no-pub -t tool/preview.dart --dart-define=KDBD_IPHONE_PREVIEW=true
```

截图时将浏览器内容视口设置为 **393 × 852 CSS px（逻辑点）**；DPR 不改变布局尺寸。
此模式固定逻辑画布为 393 × 852，并统一向路由内的 MediaQuery 提供该尺寸；较小的桌面窗口只缩放预览显示，不改变逻辑排版。
仅此 Web 预览模式模拟顶部 59、底部 34 逻辑点安全区，不绘制虚假系统状态栏。
已有系统 inset 与模拟 inset 取较大值，不相加；键盘弹出时从可用 padding 中扣除键盘遮挡。
普通 Web 不添加模拟安全区；未来原生 App 始终使用系统 MediaQuery/SafeArea。

Dock 两侧各 24，底座高 58，选中胶囊最高宽 60、高 52，图标 24、文字 10。
Dock 距安全区上缘 8；在 393 宽画布下底座宽 345，总占用高度 58 + 8 + 34 = 100。
四个 Tab 保持原有顺序、回调和导航。
