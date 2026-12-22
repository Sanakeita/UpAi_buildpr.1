import unittest
from unittest.mock import patch

from fastapi import HTTPException

from backend import main, storage


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, query, params):
        if "FROM media m" not in query or "WHERE m.user_id=?" not in query:
            raise AssertionError("The media query must stay owner scoped.")
        if "ORDER BY m.created_at DESC,m.id DESC LIMIT ?" not in query:
            raise AssertionError("Media pages need a stable ordering.")
        owner_id = params[0]
        cursor = (params[1], params[2]) if len(params) == 4 else None
        limit = params[-1]
        rows = [row for row in self.rows if row["user_id"] == owner_id]
        rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
        if cursor:
            rows = [row for row in rows if (row["created_at"], row["id"]) < cursor]
        return _Result(rows[:limit])

    def close(self):
        pass


def _row(owner_id, media_id, created_at):
    return {
        "id": media_id,
        "user_id": owner_id,
        "file_name": f"{media_id}.png",
        "mime_type": "image/png",
        "byte_size": 20,
        "duration_seconds": None,
        "created_at": created_at,
        "job_id": None,
        "path": f"{owner_id}/{media_id}.png",
        "luma_extendable": False,
    }


class MediaPaginationTests(unittest.TestCase):
    def test_cursor_round_trips_timestamp_and_media_id(self):
        media_id = "00000000-0000-0000-0000-000000000123"
        cursor = storage.encode_stable_cursor(1234.5, media_id)
        self.assertEqual(storage.decode_stable_cursor(cursor), (1234.5, media_id))

    def test_invalid_cursor_is_rejected(self):
        for cursor in ("!", "", "e30", "x" * 513):
            with self.subTest(cursor=cursor[:20]):
                with self.assertRaises(ValueError):
                    storage.decode_stable_cursor(cursor)

    def test_pages_are_stable_and_never_cross_user_boundaries(self):
        first_id = "00000000-0000-0000-0000-000000000003"
        second_id = "00000000-0000-0000-0000-000000000002"
        third_id = "00000000-0000-0000-0000-000000000001"
        rows = [
            _row("alice", third_id, 10.0),
            _row("alice", first_id, 10.0),
            _row("alice", second_id, 10.0),
            _row("bob", "00000000-0000-0000-0000-000000000099", 20.0),
        ]
        with patch("backend.storage.connect", return_value=_Connection(rows)):
            page_one, cursor = storage.media_list("alice", limit=2)
            page_two, next_cursor = storage.media_list("alice", limit=2, cursor=cursor)

        self.assertEqual([item["id"] for item in page_one], [first_id, second_id])
        self.assertEqual([item["id"] for item in page_two], [third_id])
        self.assertIsNotNone(cursor)
        self.assertIsNone(next_cursor)
        self.assertTrue(all(item["user_id"] == "alice" for item in page_one + page_two))


class MediaApiPaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_media_api_signs_only_owner_scoped_page_items(self):
        item = {
            "id": "00000000-0000-0000-0000-000000000001",
            "path": "private/object.png",
            "file_name": "object.png",
            "mime_type": "image/png",
            "byte_size": 20,
            "created_at": 1.0,
        }
        with patch.object(main, "media_list", return_value=([item.copy()], "next")), patch.object(
            main, "create_signed_url", return_value="/signed/object"
        ) as signed:
            result = await main.get_media("alice", None, 100)

        signed.assert_called_once_with("private/object.png")
        self.assertEqual(result["next_cursor"], "next")
        self.assertEqual(result["items"][0]["download_url"], "/signed/object")
        self.assertNotIn("path", result["items"][0])

    async def test_invalid_media_cursor_returns_client_error(self):
        with patch.object(main, "media_list", side_effect=ValueError("invalid cursor")):
            with self.assertRaises(HTTPException) as caught:
                await main.get_media("alice", "invalid", 100)

        self.assertEqual(caught.exception.status_code, 400)


class _ProjectConnection(_Connection):
    def execute(self, query, params):
        if "FROM public.projects" not in query or "WHERE user_id=?::uuid" not in query:
            raise AssertionError("The project query must stay owner scoped.")
        if "ORDER BY updated_at DESC,id DESC LIMIT ?" not in query:
            raise AssertionError("Project pages need a stable ordering.")
        owner_id = params[0]
        cursor = (params[1], params[2]) if len(params) == 4 else None
        limit = params[-1]
        rows = [row for row in self.rows if row["user_id"] == owner_id]
        rows.sort(key=lambda row: (row["updated_at"], row["id"]), reverse=True)
        if cursor:
            rows = [row for row in rows if (row["updated_at"], row["id"]) < cursor]
        return _Result(rows[:limit])


class ProjectPaginationTests(unittest.IsolatedAsyncioTestCase):
    async def test_project_pages_keep_stable_owner_scoped_order(self):
        owner_id = "11111111-1111-1111-1111-111111111111"
        first_id = "00000000-0000-0000-0000-000000000003"
        second_id = "00000000-0000-0000-0000-000000000002"
        third_id = "00000000-0000-0000-0000-000000000001"
        rows = [
            {"id": first_id, "user_id": owner_id, "name": "First", "document": {}, "version": 1, "updated_at": 10.0},
            {"id": second_id, "user_id": owner_id, "name": "Second", "document": {}, "version": 1, "updated_at": 10.0},
            {"id": third_id, "user_id": owner_id, "name": "Third", "document": {}, "version": 1, "updated_at": 10.0},
            {"id": "00000000-0000-0000-0000-000000000099", "user_id": "22222222-2222-2222-2222-222222222222", "name": "Other", "document": {}, "version": 1, "updated_at": 20.0},
        ]
        with patch.object(main, "connect", return_value=_ProjectConnection(rows)):
            page_one = await main.list_projects(owner_id, None, 2)
            page_two = await main.list_projects(owner_id, page_one["next_cursor"], 2)

        self.assertEqual([item["id"] for item in page_one["items"]], [first_id, second_id])
        self.assertEqual([item["id"] for item in page_two["items"]], [third_id])
        self.assertIsNotNone(page_one["next_cursor"])
        self.assertIsNone(page_two["next_cursor"])

    async def test_invalid_project_cursor_returns_client_error(self):
        with self.assertRaises(HTTPException) as caught:
            await main.list_projects("11111111-1111-1111-1111-111111111111", "invalid", 50)

        self.assertEqual(caught.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
