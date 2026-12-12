"""Read the public plugin index and verify package bytes before local import."""

from base64 import b64decode
from binascii import Error as Base64Error
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..fonts import APP_VERSION
from .plugin_catalog import MAX_ICON_BYTES, MAX_PACKAGE_BYTES, PERMISSIONS, PLUGIN_ID, read_archive, validated_icon, version_tuple


REPOSITORY = "https://github.com/lixiang1haoo-glitch/InkStruct-Plugins"
LEGACY_CATALOG_URL = "https://raw.githubusercontent.com/lixiang1haoo-glitch/InkStruct-Plugins/main/catalog.json"
CATALOG_URL = LEGACY_CATALOG_URL.replace("catalog.json", "catalog-v2.json")
MAX_CATALOG_BYTES = 2 * 1024 * 1024
MAX_ENTRIES = 250
ASSET_URL = re.compile(re.escape(REPOSITORY) + r"/releases/download/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.inkplugin")
GITHUB_DOWNLOAD_HOSTS = {
    "github.com", "raw.githubusercontent.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com", "github-releases.githubusercontent.com",
}


@dataclass(frozen=True)
class RegistryEntry:
    id: str
    version: str
    name: str
    author: str
    description: str
    minimum: str
    maximum: str
    permissions: frozenset[str]
    icon: bytes
    url: str
    digest: str
    size: int

    @property
    def compatible(self):
        app = version_tuple(APP_VERSION)
        return version_tuple(self.minimum) <= app and (not self.maximum or app < version_tuple(self.maximum))


class GitHubRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, location):
        destination = urlsplit(location)
        if (destination.scheme != "https" or destination.netloc not in GITHUB_DOWNLOAD_HOSTS
                or destination.fragment):
            raise ValueError("GitHub 下载跳转到了目录之外的地址。")
        return super().redirect_request(request, fp, code, message, headers, location)


def fetch(url, limit):
    """Use a bounded, unauthenticated HTTPS download with normal proxy and TLS settings."""
    if url not in {CATALOG_URL, LEGACY_CATALOG_URL} and not ASSET_URL.fullmatch(url):
        raise ValueError("线上插件的下载地址无效。")
    request = Request(url, headers={"User-Agent": f"InkStruct/{APP_VERSION}", "Accept-Encoding": "identity"})
    for attempt in range(2):
        try:
            with build_opener(GitHubRedirects()).open(request, timeout=10) as response:
                if response.headers.get("Content-Length") and int(response.headers["Content-Length"]) > limit:
                    raise ValueError("线上文件大小超出限制。")
                data = response.read(limit + 1)
            break
        except HTTPError as error:
            if attempt or error.code not in {408, 500, 502, 503, 504}:
                raise
        except (URLError, ConnectionError, TimeoutError, HTTPException):
            if attempt:
                raise
    if len(data) > limit:
        raise ValueError("线上文件大小超出限制。")
    return data


def text_field(item, name, limit, *, allow_empty=False):
    field = item[name]
    if not isinstance(field, str) or len(field) > limit or (not field.strip() and not allow_empty):
        raise ValueError(f"线上目录的 {name} 字段无效。")
    return field


def catalog_icon(value):
    if not isinstance(value, str) or len(value) > ((MAX_ICON_BYTES + 2) // 3) * 4:
        return b""
    try:
        return validated_icon(b64decode(value, validate=True))
    except (ValueError, Base64Error):
        return b""


def parse_catalog(content):
    if len(content) > MAX_CATALOG_BYTES:
        raise ValueError("线上目录大小超出限制。")
    data = json.loads(content)
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data["schema_version"] not in {1, 2} or not isinstance(data.get("plugins"), list)
            or len(data["plugins"]) > MAX_ENTRIES):
        raise ValueError("线上插件目录格式不受支持。")
    entries = {}
    for item in data["plugins"]:
        if not isinstance(item, dict):
            raise ValueError("线上目录含无效插件记录。")
        plugin_id = text_field(item, "id", 96)
        if not PLUGIN_ID.fullmatch(plugin_id) or plugin_id in entries:
            raise ValueError("线上目录含无效或重复的插件标识。")
        version = text_field(item, "version", 24)
        version_tuple(version)
        host = item["host"]
        if not isinstance(host, dict):
            raise ValueError("线上目录的宿主版本区间无效。")
        minimum, maximum = host["min"], host.get("max_exclusive", "")
        if not isinstance(minimum, str) or not isinstance(maximum, str):
            raise ValueError("线上目录的宿主版本区间无效。")
        minimum_value = version_tuple(minimum)
        if maximum and minimum_value >= version_tuple(maximum):
            raise ValueError("线上目录的宿主版本区间无效。")
        permissions = item["permissions"]
        if (not isinstance(permissions, list) or any(not isinstance(key, str) for key in permissions)
                or not set(permissions) or not set(permissions) <= PERMISSIONS):
            raise ValueError("线上目录含当前应用无法识别的插件权限。")
        url, digest, size = text_field(item, "url", 350), text_field(item, "sha256", 64), item["size"]
        if (not ASSET_URL.fullmatch(url) or not re.fullmatch("[a-f0-9]{64}", digest)
                or type(size) is not int or not 0 < size <= MAX_PACKAGE_BYTES):
            raise ValueError("线上目录含无效的下载记录。")
        entries[plugin_id] = RegistryEntry(
            plugin_id, version, text_field(item, "name", 80), text_field(item, "author", 120),
            text_field(item, "description", 1000), minimum, maximum, frozenset(permissions),
            catalog_icon(item.get("icon")), url, digest, size,
        )
    return entries


def download_package(entry, download=fetch):
    content = download(entry.url, entry.size)
    if len(content) != entry.size or sha256(content).hexdigest() != entry.digest:
        raise ValueError("下载文件与线上目录的校验值不一致。请刷新目录后重试。")
    packaged = read_archive(content)
    if (packaged.plugin_id != entry.id or packaged.version != entry.version
            or packaged.permissions != entry.permissions or packaged.name != entry.name
            or packaged.author != entry.author or (packaged.minimum, packaged.maximum) != (entry.minimum, entry.maximum)):
        raise ValueError("插件包的清单与线上目录不一致。")
    if not packaged.compatible:
        raise ValueError(f"此插件与 InkStruct {APP_VERSION} 不兼容。")
    return content
