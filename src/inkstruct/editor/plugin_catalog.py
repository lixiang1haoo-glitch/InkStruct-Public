"""Read declarative plugin packages and persist the workspace activation state."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile
from zlib import error as ZipDataError

from .review import atomic_write
from .plugin_contract import HOOK_PERMISSIONS, PERMISSION_TEXT
from .plugin_options import effective_options, read_options, validate_options
from ..fonts import APP_VERSION
from ..drawing.line_grid import LineGrid


MAX_UI_BYTES = 128 * 1024
MAX_PACKAGE_BYTES = 16 * 1024 * 1024
MAX_MODULE_BYTES = 8 * 1024 * 1024
MAX_ICON_BYTES = 64 * 1024
MAX_ICON_SIDE = 256
PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
PLUGIN_ID = re.compile(r"[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*){2,}")
PERMISSIONS = set(PERMISSION_TEXT)
BUNDLED = Path(__file__).with_name("resources") / "plugins" / "resume"
PLOTTER_PLACEMENTS = {
    ("plotter.controls", "plotter.start", "before"),
    ("plotter.controls", "plotter.start", "after"),
    ("plotter.menu", "plotter.operations", "within"),
}
DRAWING_PLACEMENT = ("drawing.file", "drawing.new", "after")


def ui_text(value):
    return isinstance(value, str) and 0 < len(value) <= 240


@dataclass(frozen=True)
class Contribution:
    plugin_id: str
    commands: tuple[dict, ...]
    views: dict
    name: str
    version: str
    author: str
    description: str
    minimum: str
    maximum: str
    compatible: bool
    permissions: frozenset[str]
    icon: bytes = b""
    options: tuple = ()
    hooks: dict | None = None
    module: bytes = b""
    settings_view: dict | None = None


def read_icon(read, name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,63}\.png", name):
        return b""
    try:
        raw = read(name)
    except (KeyError, OSError, BadZipFile, ZipDataError, RuntimeError, NotImplementedError):
        return b""
    return validated_icon(raw)


def validated_icon(raw):
    if not 33 <= len(raw) <= MAX_ICON_BYTES or not raw.startswith(PNG_HEADER):
        return b""
    width, height = (int.from_bytes(raw[offset:offset + 4], "big") for offset in (16, 20))
    return raw if 0 < width <= MAX_ICON_SIDE and 0 < height <= MAX_ICON_SIDE else b""


def read_declaration(read):
    def load(name):
        if not member_path(name, "json"):
            raise ValueError("插件清单须引用包内 JSON。")
        raw = read(name)
        if len(raw) > MAX_UI_BYTES:
            raise ValueError("插件界面清单过大。")
        return json.loads(raw)

    manifest = load("plugin.json")
    plugin_id = manifest["id"]
    if not PLUGIN_ID.fullmatch(plugin_id) or manifest.get("manifest_version") != 1:
        raise ValueError("插件标识或清单版本无效。")
    hooks = {}
    module = b""
    if manifest.get("entrypoints"):
        entrypoints = manifest["entrypoints"]
        if (not isinstance(entrypoints, dict) or set(entrypoints) != {"wasm32"}
                or not member_path(entrypoints["wasm32"], "wasm")):
            raise ValueError("此版本支持声明式界面和 wasm32 隔离计算插件。")
        if 1 not in manifest.get("protocol", []):
            raise ValueError("插件需要声明通信协议 1。")
        module = read(entrypoints["wasm32"])
        if not module.startswith(b"\0asm\x01\0\0\0") or len(module) > MAX_MODULE_BYTES:
            raise ValueError("插件模块格式无效或超过 8 MiB。")
        definitions = manifest["hooks"]
        if not isinstance(definitions, list) or not 1 <= len(definitions) <= len(HOOK_PERMISSIONS):
            raise ValueError("插件的扩展清单无效。")
        for item in definitions:
            hook, permissions = item["id"], frozenset(item["permissions"])
            if (hook in hooks or HOOK_PERMISSIONS.get(hook) != permissions
                    or 1 not in item["api_versions"]):
                raise ValueError("插件的扩展、权限或接口版本无效。")
            hooks[hook] = permissions
    elif manifest.get("hooks"):
        raise ValueError("计算扩展需要一个 wasm32 模块。")
    host = manifest["host"]
    minimum, maximum = host["min"], host.get("max_exclusive", "")
    compatible = version_tuple(minimum) <= version_tuple(APP_VERSION) and (
        not maximum or version_tuple(APP_VERSION) < version_tuple(maximum))
    name, version = manifest.get("name", plugin_id), manifest.get("version", "")
    author, description = manifest.get("author", ""), manifest.get("description", "")
    if not ui_text(name) or not all(isinstance(item, str) for item in (version, author, description)):
        raise ValueError("插件元数据无效。")
    ui = load(manifest["ui"]) if manifest.get("ui") else {
        "schema_version": 1, "permissions": [], "commands": [], "views": []
    }
    granted = set(ui["permissions"])
    if ui.get("schema_version") != 1 or (not hooks and not manifest.get("ui")) or (
            manifest.get("ui") and not {"ui.contribute"} <= granted <= PERMISSIONS):
        raise ValueError("插件需要当前宿主支持的界面权限。")
    commands = tuple(ui["commands"])
    views = {view["id"]: view for view in ui["views"]}
    settings_id = ui.get("settings_view")
    if settings_id is not None and (
            not isinstance(settings_id, str) or settings_id not in views
            or views[settings_id]["kind"] != "plotter.pressure_mapping"
            or views[settings_id]["context"] != "plugin.settings"):
        raise ValueError("插件设置须引用已开放的设置视图。")
    if len(commands) > 32 or len(views) != len(ui["views"]) or len(views) > 32:
        raise ValueError("插件的界面数量或标识无效。")
    if len({item["id"] for item in commands}) != len(commands):
        raise ValueError("插件命令标识重复。")
    panel_commands = []
    settings_view = views.get(settings_id)
    for command in commands:
        if command["open_view"] not in views or not 1 <= len(command["placements"]) <= 12:
            raise ValueError("插件命令缺少视图或挂载位置。")
        if not ui_text(command["id"]) or not ui_text(command["label"]):
            raise ValueError("插件命令缺少名称。")
        drawing = views[command["open_view"]]["context"] == "drawing.new_document"
        enabled_when = "drawing.editable" if drawing else "plotter.page_ready"
        if not isinstance(command["enabled_when"], list) or any(
                item != enabled_when for item in command["enabled_when"]):
            raise ValueError("插件命令需要未开放的状态。")
        for placement in command["placements"]:
            anchor = (placement["surface"], placement["anchor"], placement["position"])
            if (anchor != DRAWING_PLACEMENT if drawing else anchor not in PLOTTER_PLACEMENTS):
                raise ValueError("插件命令需要未开放的挂载位置。")
            if placement["overflow"] != "more":
                raise ValueError("当前书写面板仅支持移至更多菜单。")
        view = views[command["open_view"]]
        if view["context"] == "plugin.settings":
            raise ValueError("插件设置只能从插件库打开。")
        if view["kind"] == "plotter.pressure_mapping":
            # Previously installed pressure packages declared a plotter menu command.
            if settings_view is not None and settings_view != view:
                raise ValueError("插件只能声明一个设置入口。")
            settings_view = view
        else:
            panel_commands.append(command)
    for view in views.values():
        if not ui_text(view["title"]):
            raise ValueError("插件弹窗缺少标题。")
        if view["kind"] == "drawing.line_grid" and view["context"] == "drawing.new_document":
            if "drawing.document.create" not in granted:
                raise ValueError("请声明创建绘图文件的权限。")
            LineGrid.parse(view["parameters"])
            continue
        if view["kind"] == "plotter.page_orientation" and view["context"] == "plotter.page_task":
            if not {"plotter.plan.read", "plotter.orientation.propose"} <= granted:
                raise ValueError("请声明读取本页任务及设置纸面方向的权限。")
            if set(view) != {"id", "kind", "title", "context"}:
                raise ValueError("纸面方向视图由宿主提供预览、对位和确认。")
            continue
        if view["kind"] == "plotter.pressure_mapping" and view == settings_view:
            if "plotter.pressure.propose" not in granted:
                raise ValueError("请声明试调和设置书写笔高的权限。")
            if set(view) != {"id", "kind", "title", "context"}:
                raise ValueError("书写压力视图由宿主提供笔高范围和映射确认。")
            continue
        if view["kind"] != "dialog" or view["context"] != "plotter.page_task":
            raise ValueError("插件请求了当前版本尚未开放的视图。")
        if "plotter.plan.read" not in granted:
            raise ValueError("请声明读取本页任务的权限。")
        state = {key: value["initial"] for key, value in view["state"].items()}
        if len(state) > 32:
            raise ValueError("插件界面状态过多。")
        validate_tree(view["root"], granted, state, set())
    options = read_options(load(manifest["options_schema"])) if manifest.get("options_schema") else ()
    if options and settings_view:
        raise ValueError("插件只能声明一个设置入口。")
    return Contribution(plugin_id, tuple(panel_commands), views, name, version, author, description,
                        minimum, maximum, compatible, frozenset(granted.union(*hooks.values())),
                        read_icon(read, manifest.get("icon")), options, hooks, module, settings_view)


def member_path(value, suffix):
    return isinstance(value, str) and len(value) <= 192 and bool(re.fullmatch(
        rf"(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.{suffix}", value))


def version_tuple(value):
    if not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", value):
        raise ValueError("插件清单中的应用版本无效。")
    return tuple(map(int, value.split(".")))


def validate_tree(node, granted, state, ids, depth=0):
    if depth > 10 or len(ids) >= 256:
        raise ValueError("插件界面层级或控件数量超出限制。")
    if not ui_text(node["id"]) or node["id"] in ids:
        raise ValueError("插件界面控件标识无效或重复。")
    ids.add(node["id"])
    kind = node["type"]
    types = {
        "plot_preview": {"cursor": int, "follow": bool},
        "slider": {"binding": int}, "step_button": {"binding": int},
        "toggle_icon": {"binding": bool},
    }
    for field, required_type in types.get(kind, {}).items():
        if type(state.get(node[field])) is not required_type:
            raise ValueError("插件控件的状态绑定无效。")
    if kind in {"slider", "step_button"} and (node["min"] != 1 or node["max_ref"] != "context.total_strokes"):
        raise ValueError("笔画控件须使用本页笔数。")
    if kind in {"slider", "step_button", "toggle_icon", "action"} and not ui_text(node["label"]):
        raise ValueError("插件界面控件缺少名称。")
    if kind == "step_button" and (type(node["delta"]) is not int or node["delta"] not in (-1, 1)):
        raise ValueError("逐笔按键的步长须为一笔。")
    if kind == "toggle_icon" and not ui_text(node["icon"]):
        raise ValueError("插件切换控件缺少图标名称。")
    if kind == "label" and not ui_text(node["format"]):
        raise ValueError("插件界面标签缺少文字。")
    if kind in {"column", "row", "group"}:
        if kind == "group" and "label" in node and not ui_text(node["label"]):
            raise ValueError("插件组标题无效。")
        if not 1 <= len(node["children"]) <= 32:
            raise ValueError("插件界面容器的控件数量无效。")
        for child in node["children"]:
            validate_tree(child, granted, state, ids, depth + 1)
    elif kind == "action":
        action = node["action"]
        if action not in {"view.close", "plotter.start_at"} or node["style"] not in {"primary", "secondary"}:
            raise ValueError("插件请求了宿主尚未开放的动作。")
        if action == "plotter.start_at" and "plotter.start_at.propose" not in granted:
            raise ValueError("请声明起笔提案权限。")
        if action == "plotter.start_at" and type(state.get(node["selection_ref"])) is not int:
            raise ValueError("开始动作须绑定页内的笔画编号。")
    elif kind not in {"label", "slider", "step_button", "toggle_icon", "plot_preview"}:
        raise ValueError("插件使用了宿主尚未开放的控件。")


def read_archive(content):
    with ZipFile(BytesIO(content)) as archive:
        files = archive.infolist()
        if (len(files) > 16 or len({entry.filename.casefold() for entry in files}) != len(files)
                or sum(entry.file_size for entry in files) > MAX_PACKAGE_BYTES
                or any(entry.file_size > (MAX_MODULE_BYTES if entry.filename.endswith(".wasm") else MAX_UI_BYTES)
                       or entry.flag_bits & 1 for entry in files)):
            raise ValueError("插件包过大，或包含重复、加密内容。")
        return read_declaration(archive.read)


PLUGIN_ERRORS = (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError,
                 BadZipFile, NotImplementedError, RuntimeError)


@dataclass(frozen=True)
class PluginEntry:
    key: str
    path: Path | None
    contribution: Contribution | None
    enabled: bool = False
    reason: str = ""

    @property
    def name(self):
        if self.contribution:
            return self.contribution.name
        return self.path.stem if self.path else self.key

    @property
    def source(self):
        return "随应用提供" if self.path is None else "本地导入"


class PluginCatalog:
    def __init__(self, workspace, *, supported=True):
        self.workspace = Path(workspace)
        self.supported = supported
        self.folder = self.workspace / "plugins"
        self.settings = self.workspace / "plugin-activation.json"
        self.configurations = self.workspace / "plugin-configurations.json"
        self.entries = {}
        self.refresh()

    @staticmethod
    def package_bytes(path):
        with path.open("rb") as stream:
            content = stream.read(MAX_PACKAGE_BYTES + 1)
        if len(content) > MAX_PACKAGE_BYTES:
            raise ValueError("插件包超过 16 MiB。")
        return content

    def read_choices(self):
        try:
            raw = self.settings.read_bytes()
        except FileNotFoundError:
            return {}, None
        data = json.loads(raw)
        if (not isinstance(data, dict) or data.get("version") != 1
                or not isinstance(data.get("enabled"), dict)
                or any(not PLUGIN_ID.fullmatch(key) or type(enabled) is not bool
                       for key, enabled in data["enabled"].items())):
            raise ValueError("工作区的插件启停记录无效。")
        return data["enabled"], sha256(raw).hexdigest()

    def refresh(self):
        self.error = ""
        try:
            self.choices, self.settings_hash = self.read_choices()
        except PLUGIN_ERRORS as error:
            self.choices, self.settings_hash = {}, None
            self.error = f"无法读取工作区的插件启停记录。{error}"
        entries = {}
        seen = set()
        try:
            bundled = read_declaration(lambda name: (BUNDLED / name).read_bytes())
            entries[bundled.plugin_id] = self.entry(bundled.plugin_id, None, bundled)
            seen.add(bundled.plugin_id)
        except PLUGIN_ERRORS as error:
            # A damaged bundled contribution must not keep the editor from starting.
            key = f"内置插件 · {BUNDLED.name}"
            entries[key] = PluginEntry(key, None, None, reason=f"无法读取内置插件。{error}")
        for path in sorted(self.folder.glob("*.inkplugin")):
            try:
                plugin = read_archive(self.package_bytes(path))
                if plugin.plugin_id in seen:
                    raise ValueError("已有相同标识的插件。请检查已安装的副本。")
                seen.add(plugin.plugin_id)
                item = self.entry(path.name, path, plugin)
            except PLUGIN_ERRORS as error:
                item = PluginEntry(path.name, path, None, reason=f"无法读取插件包。{error}")
            entries[item.key] = item
        self.entries = entries

    def entry(self, key, path, plugin):
        reason = self.error
        if not plugin.compatible:
            reason = f"此插件与 InkStruct {APP_VERSION} 不兼容。"
        if not self.supports_permissions(plugin.permissions):
            reason = "当前平台未提供写字机插件功能。"
        enabled = not reason and self.choices.get(plugin.plugin_id, True)
        return PluginEntry(key, path, plugin, enabled, reason)

    def active(self):
        return tuple(sorted((item.contribution for item in self.entries.values() if item.enabled),
                            key=lambda contribution: contribution.plugin_id))

    def supports_permissions(self, permissions):
        return self.supported or not any(key.startswith("plotter.") for key in permissions)

    def read_configurations(self):
        try:
            content = self.configurations.read_bytes()
        except FileNotFoundError:
            return {}, None
        data = json.loads(content)
        if (not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("plugins"), dict)
                or any(not isinstance(values, dict) or not PLUGIN_ID.fullmatch(key)
                       for key, values in data["plugins"].items())):
            raise ValueError("插件设置记录无法读取。")
        return data["plugins"], sha256(content).hexdigest()

    def options_for(self, plugin):
        if not plugin.options:
            return {}
        items, _ = self.read_configurations()
        return effective_options(plugin.options, items.get(plugin.plugin_id, {}))

    def save_options(self, plugin, values):
        validate_options(plugin.options, values)
        items, digest = self.read_configurations()
        items[plugin.plugin_id] = values
        content = json.dumps({"version": 1, "plugins": items}, ensure_ascii=False, allow_nan=False,
                             sort_keys=True, indent=2).encode("utf-8") + b"\n"
        atomic_write(self.configurations, content, digest)

    def save_choice(self, plugin_id, enabled):
        if self.error:
            raise ValueError(self.error)
        choices = {**self.choices, plugin_id: enabled}
        raw = json.dumps({"version": 1, "enabled": choices}, indent=2, sort_keys=True).encode("utf-8") + b"\n"
        self.settings_hash = atomic_write(self.settings, raw, self.settings_hash)
        self.choices = choices

    def set_enabled(self, key, enabled):
        item = self.entries[key]
        if item.reason:
            raise ValueError(item.reason)
        self.save_choice(item.contribution.plugin_id, enabled)
        self.refresh()

    def install(self, path):
        return self.install_content(self.package_bytes(path))

    def install_content(self, content):
        if len(content) > MAX_PACKAGE_BYTES:
            raise ValueError("插件包超过 16 MiB。")
        plugin = read_archive(content)
        if not plugin.compatible:
            raise ValueError(f"此插件与 InkStruct {APP_VERSION} 不兼容。")
        if any(item.contribution and item.contribution.plugin_id == plugin.plugin_id for item in self.entries.values()):
            raise ValueError("此插件已在库中。")
        target = self.folder / (plugin.plugin_id + ".inkplugin")
        if target.exists():
            raise ValueError("工作区已有同名文件，请先在插件库检查。")
        self.save_choice(plugin.plugin_id, False)
        atomic_write(target, content)
        self.refresh()
        return target.name

    def switch_package(self, key, content):
        item = self.entries[key]
        current = item.contribution
        if not item.path or current is None or len(content) > MAX_PACKAGE_BYTES:
            raise ValueError("请选择可替换的本地插件。")
        new = read_archive(content)
        if new.plugin_id != current.plugin_id or not new.compatible or not self.supports_permissions(new.permissions):
            raise ValueError("插件标识或宿主版本不匹配。")
        if version_tuple(new.version) <= version_tuple(current.version):
            raise ValueError("更新包须使用更高的插件版本号。")
        old = self.package_bytes(item.path)
        if read_archive(old) != current:
            raise ValueError("插件文件已变化，请刷新后重试。")
        if not new.permissions <= current.permissions:
            self.save_choice(current.plugin_id, False)
        atomic_write(item.path, content, sha256(old).hexdigest())
        self.refresh()

    def remove(self, key):
        item = self.entries[key]
        if item.path is None:
            raise ValueError("随应用提供的插件可以停用。")
        item.path.unlink()
        self.refresh()
