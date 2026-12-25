#!/bin/zsh
icon_folder="${0:A:h}"
/opt/anaconda3/envs/kandongbaodan/bin/python "$icon_folder/prepare.py"
echo "按回车关闭窗口"
read
