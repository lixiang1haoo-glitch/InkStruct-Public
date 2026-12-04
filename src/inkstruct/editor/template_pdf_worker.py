"""Private newline-JSON PDF service; PDF parsing never runs in the GUI process."""

import base64
from io import BytesIO
import json
import sys
from dataclasses import asdict

from PySide6 import QtWidgets

from ..document.template_authoring import parse_template, template_json
from .template_pdf import PdfReference

MAX_MESSAGE_BYTES = 3 * 1024 * 1024


def main():
    # Windows PDF uses a multithreaded COM apartment. QApplication would
    # initialize an incompatible single-threaded apartment on this worker.
    app = QtWidgets.QApplication([]) if sys.platform != "win32" else None
    pdf = None
    try:
        while raw := sys.stdin.buffer.readline(MAX_MESSAGE_BYTES + 1):
            try:
                if len(raw) > MAX_MESSAGE_BYTES:
                    raise ValueError("PDF 导入请求超过限制")
                request = json.loads(raw)
                action = request["action"]
                if action in {"open", "import", "read_page", "preview_page"}:
                    if pdf is not None:
                        pdf.close()
                        pdf = None
                    pdf = PdfReference(request["path"])
                    result = {
                        "action": action,
                        "page_count": pdf.page_count,
                        "source_sha256": pdf.source_sha256,
                    }
                    if action == "preview_page":
                        if pdf.source_sha256 != request["sha256"]:
                            raise ValueError("PDF 已更改")
                        w, h = request["size"]
                        if (type(w) is not int or type(h) is not int or not 1 <= min(w,h)
                                or max(w,h) > 8192 or w*h > 16_000_000):
                            raise ValueError("预览尺寸超出范围")
                        index = request["index"]
                        pdf.page_size_mm(index)
                        image = pdf.document.render(index, w, h)
                        out = BytesIO()
                        image.save(out, "PNG")
                        if out.tell() > 2_000_000:
                            out = BytesIO()
                            image.convert("RGB").save(out, "JPEG", quality=92)
                        result["preview"] = base64.b64encode(out.getvalue()).decode("ascii")
                    if action == "read_page":
                        index = request["index"]
                        result.update(background=asdict(pdf.background(index)), size_mm=pdf.page_size_mm(index))
                    if action == "import":
                        index = request["index"]
                        template = pdf.apply(
                            parse_template(request["template"]),
                            request["face"],
                            index,
                            mode=request["mode"],
                        )
                        result.update(
                            template=template_json(template), size_mm=pdf.page_size_mm(index)
                        )
                elif action == "render" and pdf is not None:
                    from ..document.paper_candidates import body_candidates
                    index = request["index"]
                    background = pdf.background(index)
                    size = pdf.page_size_mm(index)
                    target = request.get("frame_size") or size
                    if request.get("form_fields"):
                        from ..document.form_recognition import recognize
                        from .paper_ocr import printed_words
                        frames, fields = recognize(background, *target, printed_words)
                    else:
                        frames, fields = body_candidates(background, *target), ()
                    result = {
                        "action": action,
                        "index": index,
                        "size_mm": size,
                        "background": asdict(background),
                        "body_frames": [asdict(f) for f in frames if f.role == "body"],
                        "field_frames": [asdict(f) for f in frames if f.role == "field"],
                        "fields": [asdict(f) for f in fields],
                    }
                else:
                    raise ValueError("PDF 请求无效或文件未打开")
                response = {"ok": True, "result": result}
            except Exception as error:  # noqa: BLE001 - isolated worker boundary
                response = {"ok": False, "error": str(error)}
            line = json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n"
            sys.stdout.buffer.write(line.encode("utf-8"))
            sys.stdout.buffer.flush()
    finally:
        if pdf is not None:
            pdf.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
