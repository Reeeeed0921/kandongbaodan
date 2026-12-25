#!/bin/zsh
icon_folder="${0:A:h}"
python3 "$icon_folder/deploy.py"
echo "按回车关闭窗口"
read
