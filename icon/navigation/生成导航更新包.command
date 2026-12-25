#!/bin/zsh
nav_folder="${0:A:h}"
python3 "$nav_folder/build.py"
echo "按回车关闭窗口"
read
