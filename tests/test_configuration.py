from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENV_ACCESS = re.compile(r"(?:\bos\.)?(?:getenv|environ\.get)\(\s*['\"]([A-Z][A-Z0-9_]*)")
ENV_INDEX = re.compile(r"\bos\.environ\[\s*['\"]([A-Z][A-Z0-9_]*)")


class ConfigurationTests(unittest.TestCase):
    def test_env_example_lists_every_backend_environment_key(self) -> None:
        referenced: set[str] = set()
        for path in (ROOT / "backend").rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            referenced.update(ENV_ACCESS.findall(source))
            referenced.update(ENV_INDEX.findall(source))

        documented = {
            line.partition("=")[0].strip()
            for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#") and "=" in line
        }

        self.assertEqual(referenced - documented, set())


if __name__ == "__main__":
    unittest.main()
