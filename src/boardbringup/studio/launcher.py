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
    "/mz/QPh6d6YyocBQKAzmsvYbhkT/2nzPiPWmQN+sGezt79HgUN4pfeWyhWx+jfmcekqns/39eeM594PV9qa11eYrFTWpfD6dT1sv"
    "qKd8oQ//Z76QKRVSuZTWVXGiUJa+8j2FdCFvveFverJ9GR1mk1OVSSC+zKA3P6hvtXrH3/UPprKD2jKrY5lcefc6r8dLT+7xBvC/"
    "yuhIpiPV3+X19XV5A4NdXk93T3+nfPEe//f33rveSHlPslr8C9B7nSeoBIzaM6RajJRzewOcBRKMFicwhD/qSCa7c7RSnpoAVHZl"
    "Kh2E1J3+y2y5VK74zwkXgzeFMmFLqm9yz+pU94BX3Vut5ceTU8UuL5mZpAXKky4v8UoxWykT3nv/lvmnfDHR5VUzE9VkNV8pFvSF"
    "dNfKkyOZSjDTXLE6WcoAlwulPNZC/03urmQm13n03yEvUyqOTiSLGKS6ziMczVeGvHemqrViYW9SkaV1XnUyA1I3kq/tzucn/MmP"
    "Ui+pnkl0O5nJ5Rhu9NNLAeYuwBBhylSSo5VMrohuO9b25PKjXbTx6b7eQa/nt12Eg725gRT66fmtDb/faISA98rY58Fgn9NdXu9A"
    "l9c/QPucGjD2uXukkpnIYbMtuDjBwAscnHSBTfUGPNgZBbWQ4GSTniMAVi9UT3ynrPPSPPZYvjg6VvN/KcQkEE5VZXYOSP8mXRjs"
    "yeeGGMGSu1UPgz096gnQPI/N6qUeS/kahk7SFvMW9nT3+53qMEsyKQfkjC7X2F3St/53k8VSKRY6I6VydqeGObSHgkzWEteuXRsu"
    "Uh8qzY21VfP2p/v7u/z/yfYH+JPPFwYK5mmhKSZz+fEynX8dgIraBt+msqm1qTVDjtX7QKpNJEfHytVaMqcjhX8npbC8Km77nGuW"
    "velO1y661tPsUASwJJqXSmmoEYs0QoAGenoYnCBCaezPGIhKLRhnqlKlgSbLxRBFnWtex7ebBUjHGrBYdMA9rP69J+zD8v7PG59f"
    "axw9W5+71Lh42fv9ahkBfFN2ZzILji1kGIx9wm2SDW+gYKfTuC56InCJUiefzNdq5XF9k36TyvelB3rj0E4HAk8ORA1fhdfDnqQ6"
    "w6meNCN1cGN4malaecg+FPT5EP8XF8Q4ntXyIA6lqfEJ7FclP4khOujDZKFY6/LGixMYoiNNXXd5qUKls9MgyoPOKRINcgLRsUc9"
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
    needed = (logo, entry, "iframe/guide.html", "iframe/panel.html", "locales/zh-Hans.json", "locales/en.json")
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
