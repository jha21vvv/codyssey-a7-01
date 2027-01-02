"""uv.lock이 팀의 PC마다 설치되는지 본다. 그 PC용 wheel도 소스도 없는 패키지가 하나라도 있으면 `uv sync`가 멈춘다."""

import tomllib
import unittest
from pathlib import Path

from packaging.markers import Marker
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import parse_wheel_filename

ROOT = Path(__file__).parents[1]
BASE = {
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
    "python_version": "3.12",
    "python_full_version": "3.12.10",
    "extra": "",
}
PCS = {
    "Windows": ("win32", "AMD64", "Windows", "nt", ["win_amd64"]),
    "Apple 칩 맥": ("darwin", "arm64", "Darwin", "posix", list(mac_platforms((14, 0), "arm64"))),
    "Intel 맥": ("darwin", "x86_64", "Darwin", "posix", list(mac_platforms((13, 0), "x86_64"))),
}


def needed(packages, root, env, dev):
    """그 PC에 깔리는 패키지들. 딸린 것과 extra까지 따라간다"""
    first = list(root.get("dependencies", []))
    if dev:
        first += [d for group in root.get("dev-dependencies", {}).values() for d in group]
    todo, seen = [(d, "") for d in first], {}
    while todo:
        d, _ = todo.pop()
        if "marker" in d and not Marker(d["marker"]).evaluate(env):
            continue
        for p in packages[d["name"]]:
            if "version" in d and p["version"] != d["version"]:
                continue
            marks = p.get("resolution-markers")
            if "version" not in d and marks and not any(Marker(m).evaluate(env) for m in marks):
                continue
            for extra in ("", *d.get("extra", [])):
                key = (p["name"], p["version"], extra)
                if key in seen:
                    continue
                seen[key] = p
                more = p.get("optional-dependencies", {}).get(extra, []) if extra else None
                todo += [(x, "") for x in (p.get("dependencies", []) if more is None else more)]
    return {(name, version): p for (name, version, _), p in seen.items()}


class LockTest(unittest.TestCase):
    def test_every_pc_has_something_to_install(self):
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        packages = {}
        for p in lock["package"]:
            packages.setdefault(p["name"], []).append(p)
        root = packages["housing-notice-qa"][0]
        for pc, (platform, machine, system, os_name, tags) in PCS.items():
            env = BASE | {
                "sys_platform": platform,
                "platform_machine": machine,
                "platform_system": system,
                "os_name": os_name,
            }
            good = {
                *cpython_tags((3, 12), platforms=tags),
                *compatible_tags((3, 12), "cp312", tags),
            }
            for dev in (False, True):
                found = needed(packages, root, env, dev)
                self.assertGreater(len(found), 100)
                missing = [
                    f"{name} {version}"
                    for (name, version), p in found.items()
                    if not any(
                        parse_wheel_filename(w["url"].rsplit("/", 1)[1])[3] & good
                        for w in p.get("wheels", [])
                    )
                ]
                with self.subTest(pc=pc, dev=dev):
                    self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
