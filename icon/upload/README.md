# 上传入口插画

文件：带分隔页的文件夹；相册：叠放的拍立得与小狗；拍照：带闪光的条纹相机。

- references/：用户原始参考图。
- source/：内置图像工具处理的透明 PNG 母版。
- exports/：256×256 像素发布文件，界面按 42×42 显示。
- upload_source_button.dart：上传入口图标与按钮的界面母版。
- preview.png：使用实际组件导出的预览。
- prepare.py：重新导出母版，同步 frontend/assets/icons/upload/ 与按钮运行代码。

初次添加和继续添加材料共用按钮样式，保留文件/相册/拍照动作和禁用状态。
与导航图标合并发布：运行 icon/navigation/build.py 生成生产网页包，
双击 icon/更新界面图标.command，在 Mac 本机终端输入服务器密码。
本轮已上线，主程序和三张上传图标的线上哈希均与本地一致。单独的 favicon 更新命令不包含这些界面图标。
