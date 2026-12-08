---
name: inkstruct-template
description: 用 InkStruct MCP 把预印纸的图片或扫描做成可填写模板，标定毫米尺寸、安排起始和循环页、核对填写区。
---

# 制作预印模板

1. 先用 `inspect_template_image` 检查各图的表框、已有印刷行和纸边。保留用户给出的页序。有预印页码时用它核对顺序。单张循环用空的 `start_pages` 加仅含该页的 `loop_pages`，单张只出现一次时才用起始页。
2. 把现有实测值交给 `create_template`。量的是整纸就用 `sheet_size_mm`。量的是表格外框就用各页的 `table_mm`，必要时用 `table_box_pct` 标出实际量的外框。量的是其他矩形就用 `reference`，其中 `label` 指明区域、`size_mm` 为实测宽高、`box_pct` 为同一区域的图像框。工具能用附近清晰的印刷直线细化矩形，预览中的绿线使用返回的实际框。用户给了两种尺寸时可以一起核对。
3. 未裁切的 PDF 单页渲染或明确为整页、已拉正的扫描用 `full_sheet: true`。能可靠定位图中纸边时用 `paper_box_pct`，坐标为整图的左、上、右、下百分比。只有明确知道实体纸边被截掉才用 `full_sheet: false`。白边不对称、图中没找到纸边、整图条件换算结果有差异，都只能说明纸边未确认。纸边未确认时省略该参数，保留「确认是否整页」这个成本最低的选项。
4. 根据 `printed_ink_bands` 划出空白填写区。在 `pages` 的每个页面对象里填写 `frames` 或 `table_columns`。`table_columns` 从 1 开始计数，填写框从表头下方开始。带预印文字的一列用明确的空白小框。用户点名的字段按其范围制作，其余字段、序号、表头和签名留空。先自行修正 `review_printed_ink` 能解决的冲突，重试用新输出目录。
5. `template_created` 时用 `inspect_template` 核对毫米尺寸及页序，然后交付 JSON 和预览。遇到 `needs_input`，先处理能独立修正的红框，随后交付草稿，将 `next_question` 作为唯一补充要求。缺纸边时，补整纸尺寸也无法确定裁掉的边。有纸边但无比例时，整纸或可定位矩形的宽高任选一组。纸边状态未知或出现 `calibration_conflict` 时等用户答复，保留每页的实测值、填写区和页序。不要通过猜测裁切、改纸边或丢掉实测值重试。

工具只为平整且已拉正的图做毫米换算。草稿中的 `image_extent_if_full_mm` 是按整图范围换算的条件估计，描述结果时应保留这一前提。模板 JSON 可以导入模板库，预印纸首次使用时在 InkStruct 内完成实体对位。
