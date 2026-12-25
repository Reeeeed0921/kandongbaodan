"""OCR 兜底层。

与 app/parsers/ 的分工：
    parsers/ → 读取 PDF 内嵌文本层（原生解析）
    ocr/     → 扫描件 / 缺字页面的图像识别兜底（本模块）

OCR 引擎只负责「图像 → 文本」，不碰 policy_id、storage、API、parsed.json 写盘与业务状态。
对 paddleocr 采用惰性导入：未安装时 build_ocr_engine() 返回 None，
解析服务自动回退为纯原生文本层，应用仍可正常启动、原有测试不受影响。
"""
