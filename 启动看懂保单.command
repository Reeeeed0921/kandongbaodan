#!/bin/bash
ROOT="$(cd "$(dirname "$0")" && pwd -P)"
/bin/bash "$ROOT/scripts/mac/bootstrap_mac.sh" start
STATUS=$?
if [ "$STATUS" -ne 0 ]; then
  echo "操作未完成，请保留本窗口中的报错信息。"
fi
if [ -t 0 ]; then read -r -p "按回车关闭窗口……" _; fi
exit "$STATUS"
