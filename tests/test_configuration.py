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

    def test_voice_service_source_is_bundled_and_compose_builds_it(self) -> None:
        source = ROOT / "vendor" / "voicestudio-source"
        for relative in (
            "deploy/Dockerfile",
            "deploy/torch-constraints.txt",
            "deploy/uv-overrides.txt",
            "deploy/security-constraints.txt",
            "deploy/security_floors.py",
            "backend/main.py",
            "electron/package.json",
            "vendor/wheels",
            "LICENSE",
            "LICENSE-NOTICE.md",
        ):
            self.assertTrue((source / relative).exists(), relative)

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("context: ./vendor/voicestudio-source", compose)
        self.assertIn("dockerfile: deploy/Dockerfile", compose)
        self.assertIn("image: upai/voicestudio:0.6.2-beta.1", compose)

    def test_supplied_audiogpt_source_is_present_but_not_in_default_runtime(self) -> None:
        source = ROOT / "vendor" / "audiogpt-source"
        self.assertTrue((source / "audio-chatgpt.py").is_file())
        self.assertEqual((source / "LICENSE").stat().st_size, 0)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("vendor/audiogpt-source", readme)
        self.assertIn("public sharing enabled", " ".join(notices.split()))
        self.assertNotIn("audiogpt", compose.lower())


if __name__ == "__main__":
    unittest.main()
