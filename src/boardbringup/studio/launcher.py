"""Validated protocol launches and per-user Studio discovery.

The runtime credential is a local control capability, never a browser session
token. Project names received from the protocol are display hints, not paths.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

from boardbringup.ir.models import FrozenModel
from .desktop import DesktopAdapter

_ACTIONS = ("open", "dft", "workbench")
_PROTOCOL_KEY = r"Software\Classes\boardbringup"


def _has_controls(value: str) -> bool:
    return re.search(r"[\x00-\x1f\x7f-\x9f]", value) is not None or bool(
        [char for char in value if unicodedata.category(char) == "Cf"])


def validate_launch_fields(action: str, project: str | None, uuid: str | None) -> None:
    if action not in _ACTIONS:
        raise ValueError("Invalid launch action")
    if project is not None and (not project.strip() or len(project) > 120 or
            _has_controls(project) or "/" in project or "\\" in project or ".." in project):
        raise ValueError("Invalid project display name")
    if uuid is not None and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", uuid) is None:
        raise ValueError("Invalid project UUID")


class LaunchRequest(FrozenModel):
    action: Literal["open", "dft", "workbench"] = "open"
    project: str | None = None
    uuid: str | None = None

    def model_post_init(self, context: object) -> None:
        validate_launch_fields(self.action, self.project, self.uuid)


def parse_launch_uri(uri: str) -> LaunchRequest:
    if not isinstance(uri, str) or not uri.strip() or _has_controls(uri) or uri != uri.strip():
        raise ValueError("Empty or unsafe launch URI")
    if re.search(r"%(?![0-9A-Fa-f]{2})", uri):
        raise ValueError("Invalid percent encoding")
    target = urlsplit(uri)
    if (target.scheme.lower() != "boardbringup" or target.netloc.lower() != "launch" or
            target.path not in ("", "/") or "#" in uri):
        raise ValueError("Only boardbringup://launch is supported")
    parameters: dict[str, str] = {}
    for key, value in parse_qsl(target.query, keep_blank_values=True, strict_parsing=True,
                                encoding="utf-8", errors="strict", max_num_fields=4):
        if key not in ("v", "action", "project", "uuid") or key in parameters:
            raise ValueError("Unknown or duplicate launch parameter")
        if not value or _has_controls(value):
            raise ValueError("Empty or unsafe launch parameter")
        parameters[key] = value
    if parameters.pop("v", None) != "1":
        raise ValueError("Launch protocol version must be 1")
    return LaunchRequest.model_validate(parameters, strict=True)


def runtime_file_path() -> Path:
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return root / "BoardBringup" / "runtime.json"
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return root / "boardbringup" / "runtime.json"


def _safe_path(path: Path) -> Path:
    candidate = Path(os.path.abspath(path.expanduser()))
    for item in (candidate, *candidate.parents):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Symlinks and reparse points are not allowed")
    return candidate


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _json_object(raw: bytes) -> dict[str, object]:
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError("JSON object required")
    result: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError("JSON field names must be strings")
        result[key] = item
    return result


def _valid_port(port: object) -> bool:
    return isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535


def write_runtime_state(port: int, control_secret: str) -> Path:
    if not _valid_port(port) or not control_secret or _has_controls(control_secret):
        raise ValueError("Invalid runtime port or control credential")
    target = _safe_path(runtime_file_path())
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe_path(target)
    if os.name != "nt":
        target.parent.chmod(0o700)
    payload = json.dumps({"pid": os.getpid(), "port": port, "control_secret": control_secret,
                          "url": f"http://127.0.0.1:{port}"}, sort_keys=True).encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(prefix=".runtime-", dir=target.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        temporary.chmod(0o600)
        _safe_path(target)
        os.replace(temporary, target)
        if target.read_bytes() != payload:
            raise OSError("Runtime state readback failed")
    finally:
        temporary.unlink(missing_ok=True)
    return target


def read_runtime_state() -> dict[str, object] | None:
    try:
        target = _safe_path(runtime_file_path())
        with target.open("rb") as source:
            raw = source.read(16385)
        if len(raw) > 16384:
            return None
        return _json_object(raw)
    except (OSError, ValueError):
        # Missing, stale, malformed, or unsafe discovery state is not a live instance.
        return None


def remove_runtime_state(port: int, control_secret: str) -> None:
    current = read_runtime_state()
    if current is None or current.get("pid") != os.getpid() or current.get("port") != port:
        return
    credential = current.get("control_secret")
    if not isinstance(credential, str):
        return
    import secrets

    if secrets.compare_digest(credential.encode("utf-8"), control_secret.encode("utf-8")):
        _safe_path(runtime_file_path()).unlink(missing_ok=True)


def _valid_launch_url(value: object, port: int) -> bool:
    if not isinstance(value, str) or len(value) > 2048 or _has_controls(value):
        return False
    target = urlsplit(value)
    if (target.scheme != "http" or target.netloc != f"127.0.0.1:{port}" or
            target.path != "/" or target.query):
        return False
    return re.fullmatch(r"token=[A-Za-z0-9_-]{1,256}(?:&action=(?:open|dft|workbench))?",
                        target.fragment) is not None


def probe_and_launch_existing(request: LaunchRequest) -> str | None:
    state = read_runtime_state()
    if state is None:
        return None
    port = state.get("port")
    secret = state.get("control_secret")
    if not isinstance(port, int) or not _valid_port(port) or not isinstance(secret, str):
        return None
    if not secret or _has_controls(secret) or len(secret) > 4096:
        return None
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        body = json.dumps(request.model_dump(), ensure_ascii=False).encode("utf-8")
        connection.request("POST", "/api/v1/internal/launch", body=body, headers={
            "Host": f"127.0.0.1:{port}", "Content-Type": "application/json",
            "X-BoardBringup-Control": secret})
        response = connection.getresponse()
        if response.status != 200:
            return None
        raw = response.read(16385)
        if len(raw) > 16384:
            return None
        url = _json_object(raw).get("launch_url")
        return url if isinstance(url, str) and _valid_launch_url(url, port) else None
    except (OSError, ValueError, http.client.HTTPException):
        # A failed authenticated probe cannot authorize browser navigation.
        return None
    finally:
        connection.close()


def launch_from_uri(uri: str, *, dry_run: bool = False, desktop: DesktopAdapter | None = None,
                    detach_new_instance: bool = True, public_result: bool = False) -> dict[str, object]:
    """Launch Studio, with credential-free metadata for callers that print the result."""
    request = parse_launch_uri(uri)
    fields: dict[str, object] = request.model_dump()
    launch_url = probe_and_launch_existing(request)
    if launch_url is not None:
        if not dry_run and not (desktop or DesktopAdapter()).open_browser(launch_url):
            raise RuntimeError("Could not open the Studio browser tab")
        address = {"base_url": launch_url.partition("/#")[0]} if public_result else {"url": launch_url}
        return {"mode": "reused", **fields, **address}
    if dry_run:
        return {"mode": "cold_dry_run", **fields, "uri_valid": True}
    if not detach_new_instance:
        from .server import StudioServer

        server = StudioServer(desktop=desktop, write_runtime=True)
        try:
            server.start()
            launch_url = server.build_launch_url(request.action, request.project, request.uuid)
            if not server.desktop.open_browser(launch_url):
                raise RuntimeError("Could not open the Studio browser tab")
            server.wait()
        finally:
            server.shutdown()
        address = {"base_url": server.url} if public_result else {"url": launch_url}
        return {"mode": "new", **fields, **address}
    command = [sys.executable, "-m", "boardbringup", "ui", "--action", request.action]
    if request.project is not None:
        command.extend(["--launch-project", request.project])
    if request.uuid is not None:
        command.extend(["--launch-uuid", request.uuid])
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags,
                             start_new_session=os.name != "nt")
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(f"Studio exited during startup (code {child.returncode})")
        state = read_runtime_state()
        if state is not None and state.get("pid") == child.pid and _valid_port(state.get("port")):
            return {"mode": "new", **fields, "pid": child.pid, "started": True}
        time.sleep(0.1)
    late_url = probe_and_launch_existing(request)
    if late_url is not None:
        if not dry_run and not (desktop or DesktopAdapter()).open_browser(late_url):
            raise RuntimeError("Could not open the Studio browser tab")
        address = {"base_url": late_url.partition("/#")[0]} if public_result else {"url": late_url}
        return {"mode": "reused", **fields, **address}
    try:
        child.terminate()
        try:
            child.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            child.kill()
    except OSError:
        pass
    return {"mode": "new", **fields, "pid": child.pid, "started": False}


def register_windows_url_protocol(python_exe: Path | None = None) -> str:
    if os.name != "nt":
        raise RuntimeError("URL protocol registration requires Windows")
    import winreg

    executable = (python_exe or Path(sys.executable)).resolve(strict=True)
    windowless = executable.with_name("pythonw.exe")
    if windowless.is_file():
        executable = windowless
    if '"' in str(executable) or _has_controls(str(executable)):
        raise ValueError("Unsafe Python executable path")
    command = f'"{executable}" -m boardbringup launch --uri "%1"'
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _PROTOCOL_KEY, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:BoardBringup Protocol")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _PROTOCOL_KEY + r"\shell\open\command",
                           0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PROTOCOL_KEY) as key:
        if (winreg.QueryValueEx(key, "")[0] != "URL:BoardBringup Protocol" or
                winreg.QueryValueEx(key, "URL Protocol")[0] != ""):
            raise RuntimeError("Protocol registration readback failed")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PROTOCOL_KEY + r"\shell\open\command") as key:
        actual, kind = winreg.QueryValueEx(key, "")
    if actual != command or kind != winreg.REG_SZ:
        raise RuntimeError("Protocol command readback failed")
    return command


def unregister_windows_url_protocol() -> None:
    if os.name != "nt":
        raise RuntimeError("URL protocol removal requires Windows")
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PROTOCOL_KEY) as key:
            if winreg.QueryValueEx(key, "")[0] != "URL:BoardBringup Protocol":
                raise RuntimeError("Protocol key is not owned by BoardBringup")
    except FileNotFoundError:
        return
    for suffix in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _PROTOCOL_KEY + suffix)


# Generated from the checked-in extension sources. An installed wheel does not
# include repository-level extensions/ or scripts/; keep its installer usable.
_BUNDLED_EXTENSION = (
    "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"
)
_ARCHIVE_TIME = (2026, 1, 1, 0, 0, 0)


def _checkout_extension_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "extensions" / "lceda-pro-entry"


def _extension_files(source_dir: Path | None) -> dict[str, bytes]:
    root = source_dir if source_dir is not None else _checkout_extension_dir()
    root = _safe_path(root)
    if not root.exists() and source_dir is None:
        if not _BUNDLED_EXTENSION:
            raise RuntimeError("Bundled EDA extension is unavailable")
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(_BUNDLED_EXTENSION, validate=True))) as archive:
            if archive.testzip() is not None:
                raise ValueError("Bundled extension integrity check failed")
            return {name: archive.read(name) for name in archive.namelist()}
    if not root.is_dir():
        raise ValueError("Extension source directory is unavailable")
    files: dict[str, bytes] = {}
    for directory, directories, names in os.walk(root, followlinks=False):
        directories.sort()
        for child in directories:
            _safe_path(Path(directory) / child)
        for name in sorted(names):
            candidate = _safe_path(Path(directory) / name)
            if not candidate.is_file() or not candidate.is_relative_to(root):
                raise ValueError("Invalid extension source file")
            if candidate.suffix in (".eext", ".pyc") or name.startswith(".eext-"):
                continue
            files[candidate.relative_to(root).as_posix()] = candidate.read_bytes()
    return files


def _resource_name(value: object) -> str:
    if not isinstance(value, str) or not value or _has_controls(value) or "\\" in value:
        raise ValueError("Invalid extension resource path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or ":" in value:
        raise ValueError("Extension resource escapes its source directory")
    return path.as_posix()


def _menu_functions(value: object) -> list[str]:
    result: list[str] = []
    if isinstance(value, dict):
        if "registerFn" in value:
            function = value["registerFn"]
            if not isinstance(function, str) or re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", function) is None:
                raise ValueError("Invalid menu registerFn")
            result.append(function)
        for child in value.values():
            result.extend(_menu_functions(child))
    elif isinstance(value, list):
        for child in value:
            result.extend(_menu_functions(child))
    return result


def _validate_extension(files: dict[str, bytes]) -> dict[str, object]:
    if "extension.json" not in files:
        raise ValueError("extension.json is required")
    for name in files:
        if _resource_name(name) != name:
            raise ValueError("Non-canonical extension archive member")
    manifest = _json_object(files["extension.json"])
    required = ("name", "uuid", "displayName", "description", "version", "publisher", "engines",
                "license", "categories", "keywords", "images", "activationEvents", "entry",
                "dependentExtensions", "headerMenus")
    if set(required) - manifest.keys():
        raise ValueError("Extension manifest is missing required fields")
    for key in ("name", "uuid", "displayName", "description", "version", "publisher", "license", "categories", "entry"):
        value = manifest[key]
        if not isinstance(value, str) or not value.strip() or _has_controls(value):
            raise ValueError(f"Invalid manifest field: {key}")
    identifier = manifest["uuid"]
    if not isinstance(identifier, str) or re.fullmatch(r"[0-9a-f]{32}", identifier) is None:
        raise ValueError("Extension uuid must be 32 lowercase hexadecimal characters")
    name, version = manifest["name"], manifest["version"]
    if not isinstance(name, str) or re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) is None:
        raise ValueError("Invalid extension name")
    if not isinstance(version, str) or re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) is None:
        raise ValueError("Invalid extension version")
    for key in ("engines", "images", "activationEvents", "dependentExtensions", "headerMenus"):
        if not isinstance(manifest[key], dict):
            raise ValueError(f"Manifest {key} must be an object")
    engines, images, menus = manifest["engines"], manifest["images"], manifest["headerMenus"]
    if not isinstance(engines, dict) or not isinstance(engines.get("eda"), str) or not engines["eda"]:
        raise ValueError("An EDA engine constraint is required")
    keywords = manifest["keywords"]
    if not isinstance(keywords, list) or not keywords or [item for item in keywords if not isinstance(item, str)]:
        raise ValueError("Manifest keywords must be a nonempty string list")
    if not isinstance(images, dict):
        raise ValueError("Manifest images must be an object")
    logo = _resource_name(images.get("logo"))
    entry = _resource_name(manifest["entry"]) + ".js"
    needed = (logo, entry, "iframe/guide.html", "locales/zh-Hans.json", "locales/en.json")
    if set(needed) - files.keys():
        raise ValueError("Extension source is missing a required resource")
    for resource in images.values():
        if _resource_name(resource) not in files:
            raise ValueError("Manifest image is unavailable")
    if not files[logo].startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Extension logo must be a PNG")
    for locale in ("locales/zh-Hans.json", "locales/en.json"):
        _json_object(files[locale])
    if not isinstance(menus, dict) or set(("home", "schematic", "pcb")) - menus.keys():
        raise ValueError("Home, schematic, and PCB header menus are required")
    for context in ("home", "schematic", "pcb"):
        top_menus = menus[context]
        if not isinstance(top_menus, list) or not top_menus:
            raise ValueError("Header menus must be nonempty lists")
        if not _menu_functions(top_menus):
            raise ValueError("Header menus must reference entry functions")
    javascript = files[entry].decode("utf-8")
    if re.search(r"\bvar\s+edaEsbuildExportName\s*=\s*\(function\s*\(", javascript) is None:
        raise ValueError("Entry must use the EDA IIFE global export format")
    if re.search(r"https?://|token|\b[A-Za-z]:[\\/]", javascript, re.IGNORECASE):
        raise ValueError("Entry must not contain network endpoints, credentials, or filesystem paths")
    for function in ("activate", *_menu_functions(menus)):
        if (re.search(r"\bfunction\s+" + re.escape(function) + r"\s*\(", javascript) is None or
                re.search(r"\b" + re.escape(function) + r"\s*:\s*" + re.escape(function) + r"\b", javascript) is None):
            raise ValueError(f"Menu function is not defined and exported: {function}")
    return manifest


def _archive_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(files):
            member = zipfile.ZipInfo(name, date_time=_ARCHIVE_TIME)
            member.compress_type = zipfile.ZIP_DEFLATED
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            archive.writestr(member, files[name], compresslevel=9)
    return buffer.getvalue()


def build_eext(source_dir: Path | None = None, out: Path | None = None, *,
               force: bool = False) -> dict[str, object]:
    files = _extension_files(source_dir)
    manifest = _validate_extension(files)
    filename = f"{manifest['name']}_v{manifest['version']}.eext"
    if out is None:
        source = source_dir if source_dir is not None else _checkout_extension_dir()
        base = source.parent.parent if source.is_dir() else runtime_file_path().parent
        out = base / "dist" / filename
    target = _safe_path(out)
    if target.suffix.lower() != ".eext":
        raise ValueError("Extension output must use the .eext suffix")
    if target.exists() and not force:
        raise FileExistsError("Extension output already exists; use --force to replace it")
    if target.exists() and not target.is_file():
        raise ValueError("Extension output must be a regular file")
    target.parent.mkdir(parents=True, exist_ok=True)
    _safe_path(target)
    payload = _archive_bytes(files)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".eext-", suffix=".tmp", dir=target.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        with zipfile.ZipFile(temporary) as archive:
            if archive.testzip() is not None or archive.namelist() != sorted(files):
                raise ValueError("Built extension failed ZIP validation")
        _safe_path(target)
        if force:
            os.replace(temporary, target)
        else:
            # A hard link publishes the verified complete file without overwriting
            # an output created concurrently after the existence check.
            os.link(temporary, target)
        with zipfile.ZipFile(target) as archive:
            if archive.testzip() is not None or archive.namelist() != sorted(files):
                raise ValueError("Extension readback verification failed")
        actual = target.read_bytes()
        if actual != payload:
            raise ValueError("Extension bytes changed during publication")
    finally:
        temporary.unlink(missing_ok=True)
    return {"path": str(target), "sha256": hashlib.sha256(actual).hexdigest(),
            "members": sorted(files), "version": manifest["version"]}


def install_eext(*, out: Path | None = None, no_reveal: bool = False,
                 skip_protocol: bool = False) -> dict[str, object]:
    result = build_eext(out=out, force=True)
    protocol_command: str | None = None
    if os.name == "nt" and not skip_protocol:
        protocol_command = register_windows_url_protocol()
    revealed = False
    if not no_reveal:
        path = result["path"]
        if not isinstance(path, str):
            raise RuntimeError("Extension builder returned an invalid output path")
        if os.name == "nt":
            subprocess.Popen(["explorer.exe", f"/select,{path}"], close_fds=True)
        else:
            DesktopAdapter().reveal_path(Path(path))
        revealed = True
    return {**result, "protocol_registered": protocol_command is not None,
            "protocol_command": protocol_command, "revealed": revealed,
            "instruction": "嘉立创 EDA 专业版：设置 → 扩展 → 扩展管理器 → 加载扩展，选择生成的 .eext 文件。"}


def format_install_result(result: dict[str, object], *, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(result, ensure_ascii=False, indent=2)
    protocol = "已注册当前 Windows 用户的唤起协议。" if result["protocol_registered"] else "未注册唤起协议。"
    return (f"扩展已生成并校验：{result['path']}\nSHA256: {result['sha256']}\n{protocol}\n"
            f"{result['instruction']}\n未注册协议时，可运行 启动BoardBringup.bat 打开工作台。")
