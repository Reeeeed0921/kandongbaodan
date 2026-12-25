# 看懂保单图标

以后所有图标更新都从这个文件夹管理。

| 位置 | 用途 |
| --- | --- |
| source/master.png | 当前使用的高清正方形母版 |
| references/ | 用户提供的标志和立体风格参考图 |
| exports/版本号/ | 64、180、192、512 像素图标；旧导出版本会保留 |
| package/ | 最新上线包和文件校验记录 |
| current.json | 当前母版与导出版本信息 |
| prompt.txt | 当前母版的生成描述 |
| prepare.py | 导出尺寸、更新本地网页引用、打包 |
| deploy.py / install_remote.py | 密码 SSH 上传及服务器备份安装 |

## 下次换图标

1. 把新图保存为 source/master.png（正方形 PNG，至少 512×512）。
2. 双击「生成图标.command」，自动导出各尺寸，同步 frontend/web 和现有本地网页构建目录。
3. 双击「更新到服务器.command」，在新打开的 Mac 终端里输入服务器密码。

每张母版按内容生成版本号，文件名随新母版变化，减少浏览器旧图标缓存影响。
若替换母版后忘了重新生成，上线工具会停止并提示，不会上传旧图。
frontend/web/ 中的图片是网站运行需要的发布副本；母版以本目录 source/master.png 为准。
部署前会自动在服务器 /opt/kandongbaodan/backups/icons-时间戳/ 备份。
旧的 deploy/icon-update/deploy.py 命令仍可使用。服务器密码由 SSH 在终端读取，
服务器身份记录位于电脑 ~/.ssh/kdbd_known_hosts。
本次只整理本地目录并重新准备更新包，不会自动连接或修改服务器。

## 应用底部导航图标

分析、雷达、我的三个图标单独放在 navigation/，包含参考图、矢量母版、预览和导航网页更新工具。
这类图标由应用代码绘制，使用 navigation/更新导航到服务器.command 发布；上面的更新工具只用于网站品牌图标。

## 上传入口插画

文件、相册、拍照的手绘插画放在 upload/。与导航图标共用生产网页更新包，
双击「更新界面图标.command」即可同时发布这两组图标。
