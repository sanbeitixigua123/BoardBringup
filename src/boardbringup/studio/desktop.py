"""Native desktop affordances, isolated for headless tests and injection."""
from __future__ import annotations

import os
import subprocess
import webbrowser
from pathlib import Path
from typing import Literal

_FOLDER_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$owner = $null
$d = $null
try {
    $owner = New-Object System.Windows.Forms.Form
    $owner.TopMost = $true
    $owner.ShowInTaskbar = $false
    $owner.StartPosition = 'Manual'
    $owner.Location = New-Object System.Drawing.Point(-32000, -32000)
    $owner.Size = New-Object System.Drawing.Size(1, 1)
    $d = New-Object System.Windows.Forms.FolderBrowserDialog
    $owner.Show()
    $owner.Activate()
    if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
        [Console]::Write($d.SelectedPath)
    }
} finally {
    try { if ($null -ne $d) { $d.Dispose() } }
    finally { if ($null -ne $owner) { $owner.Dispose() } }
}
"""
_FILE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$owner = $null
$d = $null
try {
    $owner = New-Object System.Windows.Forms.Form
    $owner.TopMost = $true
    $owner.ShowInTaskbar = $false
    $owner.StartPosition = 'Manual'
    $owner.Location = New-Object System.Drawing.Point(-32000, -32000)
    $owner.Size = New-Object System.Drawing.Size(1, 1)
    $d = New-Object System.Windows.Forms.OpenFileDialog
    $d.Filter = 'EDA projects (*.eprj3;*.eprj2)|*.eprj3;*.eprj2|All files (*.*)|*.*'
    $d.CheckFileExists = $true
    $owner.Show()
    $owner.Activate()
    if ($d.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
        [Console]::Write($d.FileName)
    }
} finally {
    try { if ($null -ne $d) { $d.Dispose() } }
    finally { if ($null -ne $owner) { $owner.Dispose() } }
}
"""


class DesktopAdapter:
    def _pick(self, kind: Literal["directory", "file"], title: str) -> Path | None:
        if os.name == "nt":
            return self._powershell_pick(kind)
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError as error:
            raise RuntimeError("Native dialogs require tkinter on this platform") from error
        try:
            root = tk.Tk()
            try:
                root.withdraw()
                if kind == "file":
                    selected = filedialog.askopenfilename(parent=root, title=title,
                        filetypes=[("EDA project", "*.eprj3 *.eprj2"), ("All files", "*")])
                else:
                    selected = filedialog.askdirectory(parent=root, title=title, mustexist=True)
            finally:
                root.destroy()
        except Exception as error:
            raise RuntimeError("Native desktop dialog failed") from error
        return Path(selected) if selected else None

    @staticmethod
    def _powershell_pick(kind: Literal["directory", "file"]) -> Path | None:
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-Command",
                 _FILE_SCRIPT if kind == "file" else _FOLDER_SCRIPT],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=180,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("Native desktop dialog timed out after 180 seconds") from error
        except subprocess.CalledProcessError as error:
            raise RuntimeError(f"Native desktop dialog failed (exit={error.returncode})") from error
        selected = result.stdout.strip()
        return Path(selected) if selected else None

    def pick_project_dir(self) -> Path | None:
        return self._pick("directory", "选择只读源工程目录")

    def pick_project_file(self) -> Path | None:
        return self._pick("file", "选择只读源工程文件")

    def pick_workspace_dir(self) -> Path | None:
        return self._pick("directory", "选择输出工作区")

    def reveal_path(self, path: Path) -> None:
        if not path.exists():
            raise FileNotFoundError(path)
        if os.name == "nt":
            subprocess.Popen(["explorer.exe", str(path)] if path.is_dir()
                             else ["explorer.exe", "/select,", str(path)])

    def open_browser(self, url: str) -> bool:
        try:
            if webbrowser.open(url, new=2):
                return True
        except OSError:
            pass
        if os.name == "nt":
            try:
                os.startfile(url)
                return True
            except OSError:
                pass
            try:
                subprocess.Popen(["explorer.exe", url])
                return True
            except OSError:
                return False
        return False
