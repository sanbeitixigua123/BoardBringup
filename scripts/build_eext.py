"""Deterministic, dependency-free EDA extension archive builder."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Support both a checkout invocation and an installed BoardBringup environment.
_SOURCE = Path(__file__).resolve().parents[1] / "src"
if _SOURCE.is_dir():
    sys.path.insert(0, str(_SOURCE))

from boardbringup.studio.launcher import build_eext


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="确定性构建 BoardBringup EDA .eext 扩展")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(argv)
    try:
        result = build_eext(source_dir=options.source, out=options.out, force=options.force)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"构建失败：{error}", file=sys.stderr)
        return 1
    if options.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"产物：{result['path']}\nSHA256: {result['sha256']}")
        members = result["members"]
        if not isinstance(members, list):
            raise RuntimeError("Builder returned an invalid member list")
        for member in members:
            print(f"  {member}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
