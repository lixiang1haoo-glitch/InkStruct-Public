from PIL import Image, ImageDraw

from inkstruct.mcp_server import Workspace, call_tool


def inspect(workspace, image, *fields):
    return call_tool(workspace, "inspect_template_image", {
        "image": image, "requested_labels": list(fields),
    })


def test_candidate_keeps_printed_address_in_its_own_row(tmp_path, monkeypatch):
    image = Image.new("L", (600, 800), "white")
    draw = ImageDraw.Draw(image)
    for y in (60, 92, 124):
        draw.line((60, y, 480, y), fill=0, width=2)
    for x in (60, 480):
        draw.line((x, 60, x, 125), fill=0, width=2)
    words = [("Address", 69, 66, 45, 8), ("City", 69, 97, 24, 8)]
    for _, x, y, w, h in words:
        draw.rectangle((x, y, x+w, y+h), fill=0)
    image.save(tmp_path / "address.png")
    image.putpixel((0, 0), 0)
    image.save(tmp_path / "changed.png")

    monkeypatch.setattr("inkstruct.mcp_template_fields.printed_words", lambda image: words)
    workspace = Workspace(tmp_path)
    response = inspect(workspace, "address.png", {"label": "Address"})
    data = response["structuredContent"]
    match, = data["requested_label_matches"]
    assert match["status"] == "matched"
    candidate = data["printed_fields"][match["field_indices"][0]-1]
    assert 74/8 <= candidate["box_pct"][1] < candidate["box_pct"][3] < 92/8
    assert response["content"][candidate["detail_content_index"]]["mimeType"] == "image/jpeg"
    assert any(field["label"] == "City" and field["box_pct"][1] > 92/8 for field in data["printed_fields"])

    frame = {"id": "address", "candidate_id": candidate["candidate_id"]}
    page = {"id": "address_page", "label": "Address page", "image": "address.png",
            "full_sheet": True, "frames": [frame]}
    args = {"name": "Address template", "pages": [page], "start_pages": [], "loop_pages": ["address_page"],
            "sheet_size_mm": [210, 280], "output_name": "output"}
    wrong = call_tool(workspace, "create_template", {**args, "pages": [{**page, "image": "changed.png"}]})
    assert wrong["isError"] and not (tmp_path / "output").exists()
    wrong_label = call_tool(workspace, "create_template", {
        **args, "pages": [{**page, "frames": [{**frame, "label": "City"}]}],
    })
    assert wrong_label["isError"] and not (tmp_path / "output").exists()
    created = call_tool(workspace, "create_template", args)["structuredContent"]
    assert created["status"] == "template_created"
    assert created["layouts"][0]["frames"][0]["box_pct"] == candidate["box_pct"]


def test_only_homonymous_field_needs_clarification(tmp_path, monkeypatch):
    image = Image.new("L", (600, 800), "white")
    draw = ImageDraw.Draw(image)
    for y in (100, 140, 570):
        draw.line((40, y, 558, y), fill=0, width=2)
    for x in (40, 120, 275, 435, 558):
        draw.line((x, 100, x, 570), fill=0, width=2)
    words = [("日期", 140, 112, 33, 14), ("下次计划", 458, 112, 65, 14),
             ("日期", 210, 670, 35, 14), ("年", 333, 670, 14, 14),
             ("月", 395, 670, 14, 14), ("日", 465, 670, 14, 14)]
    for _, x, y, w, h in words:
        draw.rectangle((x, y, x+w, y+h), fill=0)
    image.save(tmp_path / "table.png")

    monkeypatch.setattr("inkstruct.mcp_template_fields.printed_words", lambda image: words)
    workspace = Workspace(tmp_path)
    response = inspect(workspace, "table.png", {"label": "日期"}, {"label": "下次计划"})
    data = response["structuredContent"]
    ambiguous, clear = data["requested_label_matches"]
    assert ambiguous["status"] == "ambiguous"
    assert "日期" in ambiguous["next_question"] and "下次计划" not in ambiguous["next_question"]
    assert clear["status"] == "matched" and "next_question" not in clear
    table, date = [data["printed_fields"][i-1] for i in ambiguous["field_indices"]]
    assert table["kind"] == "table_column" and table["column"] == 2
    assert date["kind"] == "date_parts" and len(date["parts"]) == 3
    assert all(part["box_pct"][1] > 80 for part in date["parts"])
    assert all(response["content"][item["detail_content_index"]]["type"] == "image" for item in (table, date))
    selected = inspect(workspace, "table.png", {"label": "日期", "scope": "table"})["structuredContent"]
    assert selected["requested_label_matches"][0]["field_indices"] == [table["index"]]

    page = {"id": "p", "label": "表格", "image": "table.png",
            "frames": [{"id": "plan", "candidate_id": data["printed_fields"][clear["field_indices"][0]-1]["candidate_id"]}]}
    result = call_tool(workspace, "create_template", {
        "name": "预览", "pages": [page], "start_pages": [], "loop_pages": ["p"],
        "output_name": "preview", "preview_only": True,
    })["structuredContent"]
    assert result["status"] == "preview_ready"
    assert "next_question" not in result and "template" not in result
    assert (tmp_path / "preview/p-preview.png").is_file()
