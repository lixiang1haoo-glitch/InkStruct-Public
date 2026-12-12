"""Exercise installed plugin permissions, the real worker, and persisted effects."""

from dataclasses import replace
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.flow_template import FlowTemplate
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import load_package, save_package
from inkstruct.document.schema import PageProfile, StyleProfile
from inkstruct.document.styles import FlowStyle
from inkstruct.editor.plugin_catalog import PluginCatalog
from inkstruct.editor.plugin_contract import HOOK_PERMISSIONS
from inkstruct.editor.plugin_results import generated_font, layout_effect
from inkstruct.editor.plugin_runner import invoke
from inkstruct.fonts.core import FontPackage, write_archive
from inkstruct.layout.blocks import body_blocks, layout_markdown
from inkstruct.layout.flow_regions import body_regions


def test_plotter_compute_proposal_rechecked_at_final_confirmation():
    from inkstruct.editor.plugin_workbench import PluginWorkbench

    calls = []
    panel = SimpleNamespace(worker=None, candidate=object(), current_page_ready=lambda: True,
                            write_blocker=lambda *_: ("", None), outdated_progress=False)
    host = SimpleNamespace(library=SimpleNamespace(panel=panel), review=lambda *_args, **_kw: True)

    def current():
        calls.append("verify")
        if len(calls) > 1:
            raise ValueError("plugin disabled")

    def submit(*, manual_start, proposal_blocker):
        assert manual_start == 3856
        proposal_blocker()
        calls.append("write")

    panel.start_writing = submit
    with pytest.raises(ValueError, match="plugin disabled"):
        PluginWorkbench.plotter(host, object(), "plotter.start_at", {"stroke_count": 5943},
                                {"first_stroke": 3857}, current)
    assert calls == ["verify", "verify"]


def module(output, *, imports="", body=None):
    wasmtime = pytest.importorskip("wasmtime")
    data = json.dumps(output).encode()
    escaped = "".join(f"\\{byte:02x}" for byte in data)
    result = body or f"i64.const {(2048 << 32) | len(data)}"
    return bytes(wasmtime.wat2wasm(f'''(module {imports}
      (memory (export "memory") 18) (data (i32.const 2048) "{escaped}")
      (func (export "inkstruct_alloc") (param i32) (result i32) i32.const 4096)
      (func (export "inkstruct_invoke") (param i32 i32) (result i64) {result}))'''))


def package(wasm, hook, version="1.0.0"):
    manifest = {
        "manifest_version": 1, "id": "org.example.extension", "name": "Extension", "version": version,
        "host": {"min": "0.2.8"}, "entrypoints": {"wasm32": "module.wasm"}, "protocol": [1],
        "hooks": [{"id": hook, "api_versions": [1], "permissions": sorted(HOOK_PERMISSIONS[hook])}],
        "options_schema": "options.json",
    }
    options = {"type": "object", "properties": {"active": {"type": "boolean", "default": True}}}
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        archive.writestr("plugin.json", json.dumps(manifest))
        archive.writestr("options.json", json.dumps(options))
        archive.writestr("module.wasm", wasm)
    return raw.getvalue()


def test_configured_worker_updates_and_keeps_settings(tmp_path):
    hook = "document.import"
    catalog = PluginCatalog(tmp_path)
    key = catalog.install_content(package(module({"markdown": "测试"}), hook))
    assert not catalog.entries[key].enabled
    catalog.set_enabled(key, True)
    plugin = catalog.entries[key].contribution
    assert catalog.options_for(plugin) == {"active": True}
    with pytest.raises(ValueError):
        catalog.save_options(plugin, {"active": 1})
    catalog.save_options(plugin, {"active": False})
    first, tag = invoke(plugin, hook, {"name": "a.txt"}, catalog.options_for(plugin), seed="0"*16)
    assert first == {"markdown": "测试"} and tag["options"] == {"active": False}
    assert invoke(plugin, hook, {"name": "a.txt"}, {"active": False}, seed="0"*16)[1] == tag
    replacement = package(module({"base64": "QQ==", "extension": "txt"}), "document.export", "1.1.0")
    catalog.switch_package(key, replacement)
    assert not catalog.entries[key].enabled
    assert catalog.entries[key].contribution.version == "1.1.0"
    with pytest.raises(ValueError, match="更高"):
        catalog.switch_package(key, package(module({"markdown": "测试"}), hook))
    assert not (catalog.folder / "previous").exists()
    assert catalog.options_for(catalog.entries[key].contribution) == {"active": False}


def test_worker_denies_imports_exhausts_fuel_and_can_cancel():
    hook = "document.import"
    plugin = SimpleNamespace(plugin_id="org.example.trap", version="1.0.0",
                             hooks={hook: HOOK_PERMISSIONS[hook]})
    plugin.module = module({}, imports='(import "wasi_snapshot_preview1" "path_open" (func))')
    with pytest.raises(ValueError, match="WASI"):
        invoke(plugin, hook, {}, {})
    plugin.module = module({}, body="(loop (br 0)) unreachable")
    with pytest.raises(ValueError, match="error while executing"):
        invoke(plugin, hook, {}, {})
    with pytest.raises(InterruptedError):
        invoke(plugin, hook, {}, {}, cancelled=lambda: True)


@pytest.mark.parametrize("use_template", [False, True])
def test_pagination_and_decoration_reopen_without_plugin(tmp_path, use_template):
    owner = SimpleNamespace(plugin_id="org.example.effects")
    session = SourceSession("123\n\n456")
    document = parse_markdown(session)
    template = FlowTemplate.ordinary(width_mm=90, height_mm=110) if use_template else None
    base = FlowStyle(template=template)
    page, style = PageProfile(90, 110, 10), StyleProfile()
    regions = body_regions(base, page, 1, style.stroke_width_mm)
    blocks = [{"id": block.node.node_id} for block in body_blocks(document, base)]
    evidence = {"plugin_id": owner.plugin_id, "seed": "9"*16}
    layout = layout_effect(owner, "layout.paginate", {"blocks": blocks},
                           {"page_break_before": [blocks[1]["id"]]}, evidence)
    addition = layout_effect(owner, "layout.decorate", {"page": 1, "regions_mm": regions},
                             {"strokes": [[[24, 26], [38, 28]]]}, evidence)
    flow = replace(base, plugin_effects=(layout, addition))
    resolver = AssetResolver(builtin_numbers=True)
    before = layout_markdown(document, resolver, page=page, style=style, flow=flow)
    assert len(before.pages) == 2 and before.pages[1].paint_ops[-1].points == ((24, 26), (38, 28))
    path = tmp_path / "frozen.inkdoc"
    save_package(path, session, resolver, page, style, flow=flow)
    saved = load_package(path)
    restored = layout_markdown(parse_markdown(saved.session), saved.resolver, flow=saved.flow,
                               page=saved.page, style=saved.style)
    assert before.pages == restored.pages and saved.flow.plugin_effects == flow.plugin_effects


def test_generation_creates_native_font_with_provenance(tmp_path):
    plugin = SimpleNamespace(plugin_id="org.example.gen", version="1.0.0", name="Test")
    data = {"candidates": [{"character": "A", "strokes": [[[0, .8], [.5, 0], [1, .8]]]}]}
    provenance = {"plugin_id": plugin.plugin_id, "version": plugin.version, "seed": "1"*16}
    records, members, manifest = generated_font(plugin, {"characters": "A"}, data, provenance)
    target = tmp_path / "external.inkfont"
    write_archive(target, members, manifest)
    assert FontPackage(target).index["candidates"][0]["candidate_id"] == records[0]["candidate_id"]
