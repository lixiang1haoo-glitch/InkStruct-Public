---
name: inkstruct-template
description: 用 InkStruct MCP 把预印纸的图片或扫描做成可填写模板，标定毫米尺寸、安排起始和循环页、核对填写区。
---

# 制作预印模板

1. 用 `inspect_template_image` 检查各图的纸边、表框和印刷字段。已知印刷字段名时，将它们作为 `requested_labels: [{"label": "字段名"}]` 传入，一次检查该页所需的字段。只有用户已经指明表格内外时才设置 `scope`。保留用户给出的页序，有预印页码时用它核对。单张循环用空的 `start_pages` 加仅含该页的 `loop_pages`。
2. 把现有实测值交给 `create_template`。量的是整纸就用 `sheet_size_mm`。量的是表格外框就用各页的 `table_mm`，必要时用 `table_box_pct` 标出实际量的外框。量的是其他矩形就用 `reference`，其中 `label` 指明区域、`size_mm` 为实测宽高、`box_pct` 为同一区域的图像框。工具能用附近清晰的印刷直线细化矩形，预览中的绿线使用返回的实际框。用户给了两种尺寸时可以一起核对。
3. 未裁切的 PDF 单页渲染或明确为整页、已拉正的扫描用 `full_sheet: true`。能可靠定位图中纸边时用 `paper_box_pct`，坐标为整图的左、上、右、下百分比。只有明确知道实体纸边被截掉才用 `full_sheet: false`。白边不对称、图中没找到纸边、整图条件换算结果有差异，都只能说明纸边未确认。纸边未确认时省略该参数，保留「确认是否整页」这个成本最低的选项。
4. 用 `requested_label_matches` 找到 `printed_fields` 的编号，查看对应局部图。橙框是印刷标签，蓝框是同栏空白区或长填写区的顶部。名称和位置都核对后，将 `{"id": "address", "candidate_id": "候选原值"}` 放进对应页面的 `pages[i].frames`，工具会取印刷标签与精确坐标。多个同名候选且指令无法区分时，直接转述该项的 `next_question`，留出待确认栏。候选缺失时先看整页图和 `printed_ink_bands`，能明确定位才用手工 `label`、`box_pct`。序号、表头、签名及用户未点名的字段留空。先自行修正 `review_printed_ink` 中可解决的冲突。
5. 只核对填写区和页序，或仍有一栏待确认时，用 `create_template(preview_only: true)` 交付预览，标定留待正式制作。`template_created` 时用 `inspect_template` 核对毫米尺寸及页序，然后交付 JSON 和预览。正式制作时遇到 `needs_input`，先处理能独立修正的红框，再交付草稿，将标定的 `next_question` 作为唯一补充要求。缺纸边时，补整纸尺寸也无法确定裁掉的边。有纸边但无比例时，整纸或可定位矩形的宽高任选一组。纸边状态未知或出现 `calibration_conflict` 时等用户答复，保留每页的实测值、填写区和页序。

工具只为平整且已拉正的图做毫米换算。草稿中的 `image_extent_if_full_mm` 是按整图范围换算的条件估计，描述结果时应保留这一前提。模板 JSON 可以导入模板库，预印纸首次使用时在 InkStruct 内完成实体对位。
