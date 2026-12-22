from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from fastapi import HTTPException

from backend import main


class Cursor:
    def __init__(self, *, one=None, rows=None):
        self.one = one
        self.rows = rows or []

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.rows


class ExportDb:
    def __init__(self, project, media):
        self.project = project
        self.media = media

    def execute(self, query, params=()):
        if "SELECT id,title AS name,document" in query:
            if "WHERE id=?::uuid AND user_id=?::uuid" not in query or params[-1] != "user-1":
                raise AssertionError("Export must scope the project to its owner")
            return Cursor(one=self.project)
        if "SELECT id,storage_path AS path" in query:
            if "WHERE user_id=?::uuid AND id::text IN" not in query or params[0] != "user-1":
                raise AssertionError("Export should request only the referenced media ids")
            requested = set(params[1:])
            return Cursor(rows=[item for item in self.media if str(item["id"]) in requested])
        raise AssertionError(f"Unexpected export query: {query}")

    def close(self):
        pass


class ProjectExportTests(unittest.IsolatedAsyncioTestCase):
    media_id = "98d18a8c-9bf6-4cf7-9b21-9a6186374592"

    def make_project(self, document):
        return {
            "id": "project-1",
            "name": "Film UPAI",
            "document": document,
            "version": 3,
            "updated_at": "2026-12-21T00:00:00+00:00",
        }

    async def test_export_contains_project_document_and_referenced_media_bytes(self):
        document = {
            "shots": [{"act": "Act 1", "sequence": "Sequence 2", "scene": "Scene 3", "prompt": "Camera move"}],
            "clips": [{"clipId": "clip-1", "mediaId": self.media_id}],
            "lockedAssets": [self.media_id],
            "mix": {"music": 0.7},
        }
        media = [{
            "id": UUID(self.media_id),
            "path": "user-1/film.mp4",
            "file_name": "film.mp4",
            "mime_type": "video/mp4",
            "byte_size": 11,
        }]
        with tempfile.TemporaryDirectory() as directory:
            db = ExportDb(self.make_project(document), media)
            with (
                patch.object(main, "_verify_project_owner"),
                patch.object(main, "connect", return_value=db),
                patch.object(main, "download_object", return_value=b"media-bytes"),
                patch.object(main, "settings", SimpleNamespace(data_dir=Path(directory))),
            ):
                response = await main.export_project("project-1", "user-1")
            try:
                with zipfile.ZipFile(response.path) as archive:
                    self.assertEqual(archive.read(f"media/{self.media_id}_film.mp4"), b"media-bytes")
                    exported = json.loads(archive.read("project.json"))
                    manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual(exported["document"], document)
                self.assertEqual(manifest["media"][0]["mime_type"], "video/mp4")
            finally:
                Path(response.path).unlink(missing_ok=True)

    async def test_export_rejects_missing_referenced_media(self):
        document = {"clips": [{"media_id": "missing-media"}]}
        with tempfile.TemporaryDirectory() as directory:
            db = ExportDb(self.make_project(document), [])
            with (
                patch.object(main, "_verify_project_owner"),
                patch.object(main, "connect", return_value=db),
                patch.object(main, "settings", SimpleNamespace(data_dir=Path(directory))),
            ):
                with self.assertRaises(HTTPException) as error:
                    await main.export_project("project-1", "user-1")
            self.assertEqual(error.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
