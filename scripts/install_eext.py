"""Build and reveal the EDA extension; never edit EDA user databases."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[1] / "src"
if _SOURCE.is_dir():
    sys.path.insert(0, str(_SOURCE))

from boardbringup.studio.launcher import format_install_result, install_eext


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成扩展并配置当前用户的 BoardBringup 入口")
    parser.add_argument("--no-reveal", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--skip-protocol", action="store_true")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(argv)
    try:
        result = install_eext(out=options.out, no_reveal=options.no_reveal,
                              skip_protocol=options.skip_protocol)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"安装入口失败：{error}", file=sys.stderr)
        return 1
    print(format_install_result(result, as_json=options.json))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
