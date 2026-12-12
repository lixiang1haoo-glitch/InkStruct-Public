from pathlib import Path
from zipfile import ZipFile

from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import load_package
from inkstruct.mcp_server import Workspace, call_tool
from verify_public_windows import synthetic_font


def invoke(root, tool, **arguments):
    return call_tool(Workspace(root), tool, arguments)["structuredContent"]


def word_fixture(path, body):
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml",
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f"<w:body>{body}</w:body></w:document>")


def pdf_fixture(path, text=None):
    pdf = PdfWriter()
    page = pdf.add_blank_page(width=612, height=792)
    if text is not None:
        name = NameObject
        page[name("/Resources")] = DictionaryObject({
            name("/Font"): DictionaryObject({name("/F1"): DictionaryObject({
                name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                name("/BaseFont"): name("/Helvetica"),
            })}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 30 730 Td ({text}) Tj ET".encode("ascii"))
        page.replace_contents(stream)
    pdf.write(path)


def test_word_to_reopenable_project_preserves_paragraphs_and_numbers(tmp_path):
    source = tmp_path / "notes.docx"
    word_fixture(source, '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                 '<w:r><w:t>123</w:t></w:r></w:p><w:p><w:r><w:t>456</w:t></w:r></w:p>')
    loaded = invoke(tmp_path, "inspect_project_source", file=source.name)
    assert loaded["source"] == "# 123\n\n456"
    font = synthetic_font(tmp_path)
    args = dict(source_file=source.name, output="notes.inkdoc", font=font.name)
    result = invoke(tmp_path, "create_project", **args)
    assert result["status"] == "project_created"
    path = Path(result["project"])
    assert load_package(path).session.source == loaded["source"]
    assert invoke(tmp_path, "inspect_project", project=path.name)["issue_group_count"] == 0
    before = path.read_bytes()
    assert invoke(tmp_path, "create_project", **args)["status"] == "error"
    assert path.read_bytes() == before


def test_pdf_text_and_missing_scan_are_distinguished(tmp_path):
    pdf_fixture(tmp_path / "text.pdf", "12345")
    extracted = invoke(tmp_path, "inspect_project_source", file="text.pdf")
    assert extracted["source"] == "12345" and extracted["content_mode"] == "plain-text"
    font = synthetic_font(tmp_path)
    assert invoke(tmp_path, "create_project", source_file="text.pdf", output="from-pdf.inkdoc",
                  font=font.name)["status"] == "project_created"
    pdf_fixture(tmp_path / "scan.pdf")
    scan = invoke(tmp_path, "create_project", source_file="scan.pdf", output="scan.inkdoc",
                  font=font.name)
    assert scan["status"] == "needs_input" and scan["pdf_pages_without_text"] == [1]
    assert not (tmp_path / "scan.inkdoc").exists()


def test_fields_use_native_template_ids_and_media_is_embedded(tmp_path):
    Image.new("RGB", (400, 600), "white").save(tmp_path / "paper.png")
    page = dict(id="p", label="记录", image="paper.png", full_sheet=True, frames=[
        dict(id="reading", label="读数", box_pct=[20, 20, 75, 40]),
        dict(id="body", label="正文", role="body", box_pct=[20, 50, 75, 85]),
    ])
    created = invoke(tmp_path, "create_template", name="记录", pages=[page],
                     start_pages=[], loop_pages=["p"], output_name="paper", sheet_size_mm=[200, 300])
    font = synthetic_font(tmp_path)
    args = dict(template=created["template"], font=font.name, output="fields.inkdoc")
    assert invoke(tmp_path, "create_project", **args,
                  fields=[dict(id="typo", markdown="123")])["status"] == "error"
    result = invoke(tmp_path, "create_project", **args, fields=[dict(id="reading", markdown="123")],
                    layout={"em_mm": 4.5, "line_height_mm": 6, "image_height_mm": 30})
    assert result["status"] == "project_created"
    loaded = load_package(Path(result["project"]))
    assert loaded.session.source == ":::field reading\n123\n:::\n"
    assert loaded.flow.template.layouts[0].background
    assert (loaded.style.em_mm, loaded.style.line_height_mm, loaded.flow.image.height_mm) == (4.5, 6, 30)
    pdf_fixture(tmp_path / "body.pdf", "4.25")
    combined = invoke(tmp_path, "create_project", **{**args, "output": "combined.inkdoc"},
                      source_file="body.pdf", fields=[dict(id="reading", markdown="123")])
    assert combined["status"] == "project_created"
    actual = load_package(Path(combined["project"]))
    parsed = parse_markdown(actual.session, field_blocks=True)
    assert {occ.text for occ in parsed.occurrences} >= set("1234.25")
    Image.new("RGB", (80, 60), "black").save(tmp_path / "figure.png")
    graphic = invoke(tmp_path, "create_project", source="![](figure.png)", output="figure.inkdoc", font=font.name)
    assert graphic["status"] == "project_created" and graphic["bitmap_count"] == 1
    assert len(load_package(Path(graphic["project"])).flow.images) == 1


def test_authoring_does_not_silently_omit_material(tmp_path):
    font = synthetic_font(tmp_path)
    source = tmp_path / "has-pictures.docx"
    word_fixture(source, "<w:p><w:r><w:t>123</w:t><w:drawing/></w:r></w:p>")
    args = dict(source_file=source.name, output="draft.inkdoc", font=font.name)
    assert invoke(tmp_path, "create_project", **args)["status"] == "needs_input"
    assert not (tmp_path / "draft.inkdoc").exists()
    assert invoke(tmp_path, "create_project", **args, accept_text_only=True)["status"] == "project_created"
    missing = invoke(tmp_path, "create_project", source="未知字", output="missing.inkdoc", font=font.name)
    assert missing["status"] == "blocked" and not (tmp_path / "missing.inkdoc").exists()
