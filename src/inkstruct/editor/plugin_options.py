"""The scalar JSON Schema subset used by plugin settings and worker calls."""

from dataclasses import dataclass
from math import isfinite
import re


TYPES = {"boolean", "integer", "number", "string"}


@dataclass(frozen=True)
class Option:
    key: str
    title: str
    description: str
    kind: str
    default: object
    choices: tuple
    minimum: float | None
    maximum: float | None
    max_length: int

    def accepts(self, value):
        if self.kind == "boolean":
            valid = type(value) is bool
        elif self.kind == "string":
            valid = isinstance(value, str) and len(value) <= self.max_length
        else:
            valid = (type(value) is int or (self.kind == "number" and type(value) is float and isfinite(value)))
            valid = valid and abs(value) <= 1e9
            valid = (valid and (self.minimum is None or value >= self.minimum)
                     and (self.maximum is None or value <= self.maximum))
        return valid and (not self.choices or any(type(value) is type(item) and value == item for item in self.choices))


def read_options(schema):
    if (not isinstance(schema, dict) or schema.get("type") != "object"
            or not isinstance(schema.get("properties"), dict) or len(schema["properties"]) > 32
            or schema.get("additionalProperties", False) is not False
            or set(schema) - {"$schema", "$id", "type", "title", "description", "properties", "required",
                              "additionalProperties"}):
        raise ValueError("插件设置须声明一个有限的 JSON Schema 对象。")
    required = schema.get("required", [])
    if not isinstance(required, list) or set(required) - set(schema["properties"]):
        raise ValueError("插件设置的必填项目无效。")
    result = []
    for key, field in schema["properties"].items():
        if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", key) or not isinstance(field, dict)
                or field.get("type") not in TYPES or "default" not in field
                or set(field) - {"type", "title", "description", "default", "enum", "minimum", "maximum", "maxLength"}):
            raise ValueError(f"插件设置项 {key} 的类型或字段无效。")
        kind = field["type"]
        title, description = field.get("title", key), field.get("description", "")
        size = field.get("maxLength", 512)
        choices = field.get("enum", [])
        lower, upper = field.get("minimum"), field.get("maximum")
        if (not isinstance(title, str) or not title.strip() or len(title) > 100
                or not isinstance(description, str) or len(description) > 1024
                or type(size) is not int or not 1 <= size <= 4096
                or not isinstance(choices, list) or len(choices) > 50):
            raise ValueError(f"插件设置项 {key} 的标题、长度或选项无效。")
        for bound in (lower, upper):
            if bound is not None and (kind not in {"integer", "number"} or type(bound) not in (int, float)
                                      or (kind == "integer" and type(bound) is not int) or not -1e9 <= bound <= 1e9):
                raise ValueError(f"插件设置项 {key} 的取值范围无效。")
        if lower is not None and upper is not None and lower > upper:
            raise ValueError(f"插件设置项 {key} 的下限大于上限。")
        option = Option(key, title, description, kind, field["default"], tuple(choices), lower, upper, size)
        if not option.accepts(option.default) or any(not option.accepts(value) for value in choices):
            raise ValueError(f"插件设置项 {key} 的默认值或可选项超出允许范围。")
        result.append(option)
    return tuple(result)


def effective_options(options, saved):
    return {option.key: value if option.accepts(value) else option.default
            for option in options for value in (saved.get(option.key),)}


def validate_options(options, settings):
    if set(settings) != {option.key for option in options} or any(
            not option.accepts(settings[option.key]) for option in options):
        raise ValueError("插件设置包含未知项目或无效值。")
