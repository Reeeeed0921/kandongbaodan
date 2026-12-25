# 底部导航图标

分析：实心上升箭头；雷达：实心扫描盘；我的：实心人像。
根据用户提供参考重绘为可缩放的矢量图形，随导航的选中/未选中与深浅主题切换颜色。

- references/：三张原始参考图。
- dock_symbols.dart：图标矢量绘制母版。
- preview.png：实际导航组件导出的效果预览。
- 生成导航更新包.command：把矢量母版同步到前端，编译并打包生产网页。
- 更新导航到服务器.command：输入服务器密码后，备份并部署生产网页。

运行代码副本位于 frontend/lib/widgets/dock_symbols.dart，导航对应关系在
frontend/lib/config/navigation_items.dart。build.py 会同步矢量母版并使用生产 API 地址，禁用模拟登录。
图标属于应用界面代码，更新时需要发布编译后的前端网页；不修改后端服务。
这与上一级的网站 favicon/主屏幕图标更新工具不同。

更新包位于 package/web.tar.gz；部署会校验每个文件哈希，保留完整旧网页备份和 rollback.py。
密码仅由 SSH 在终端读取。服务器身份使用 ~/.ssh/kdbd_known_hosts，严格校验保持开启。
导航与上传入口图标已上线，主程序和三张上传插画的线上哈希均核验一致。

更新工具现已显示上传百分比、已发送大小、平均速度和预计剩余时间，并保持 SSH 连接检测。
输入密码后会开始显示进度；完整网页包约 23 MB，慢速上行网络可能需要数分钟。

## 白屏问题修复

本地 CanvasKit 的 .wasm 必须返回 application/wasm，旧版 Nginx 默认返回 application/octet-stream 会导致流式编译失败。
修复命令：在 Mac 本机运行 python3 icon/fix_startup.py，输入服务器密码，自动备份、nginx -t、重载并核对实际响应类型。
以后 deploy.py 会在更新前自动检查修复此配置。仅首页/文件 HTTP 200 不能代表浏览器成功启动。

## 雷达空心圆修复

将雷达改为独立图层上的直接绘制，减少跨渲染器的路径合并差异。
桌面 10 项检查和 Chrome 实际渲染 3 项检查通过，深色/灰色/白色圆盘均验证填充比例。
小补丁约 0.9 MB，命令：在 Mac 本机终端运行 python3 icon/fix_radar.py。
服务器未改动；等待用户密码部署。
