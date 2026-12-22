import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

from backend import credits, main


class AdminCreditPartitionTests(unittest.TestCase):
    def test_positive_adjustment_goes_to_paid_credits(self):
        self.assertEqual(credits.adjust_credit_partition(60, 10, 5), (60, 15, 75))

    def test_negative_adjustment_uses_paid_credits_first(self):
        self.assertEqual(credits.adjust_credit_partition(10, 5, -8), (7, 0, 7))

    def test_negative_adjustment_can_reduce_daily_quota(self):
        self.assertEqual(credits.adjust_credit_partition(60, 0, -10), (50, 0, 50))

    def test_adjustment_cannot_make_balance_negative_or_exceed_cap(self):
        with self.assertRaises(ValueError):
            credits.adjust_credit_partition(60, 0, -61)
        with self.assertRaises(ValueError):
            credits.adjust_credit_partition(60, 999_941, 1)

    def test_daily_partition_cannot_exceed_renewal_amount(self):
        with self.assertRaises(ValueError):
            credits.adjust_credit_partition(61, 0, 1)


class AdminPaginationTests(unittest.TestCase):
    def test_total_and_next_page_are_read_from_supabase_headers(self):
        headers = httpx.Headers(
            {
                "x-total-count": "214",
                "link": '<https://auth.example.test/admin/users?page=3&per_page=100>; rel="next", '
                '<https://auth.example.test/admin/users?page=3&per_page=100>; rel="last"',
            }
        )
        self.assertEqual(main._admin_pagination(headers, 2, 100, {"users": []}), (214, True))

    def test_last_page_uses_count_without_overstating_users(self):
        headers = httpx.Headers({"x-total-count": "214"})
        self.assertEqual(main._admin_pagination(headers, 3, 100, {"users": []}), (214, False))

    def test_missing_total_metadata_is_reported(self):
        with self.assertRaises(main.HTTPException) as error:
            main._admin_pagination(httpx.Headers(), 1, 100, {"users": []})
        self.assertEqual(error.exception.status_code, 503)


class AdminApiAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.user_id = str(uuid4())
        main.app.dependency_overrides[main.current_user] = lambda: self.user_id
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        main.app.dependency_overrides.pop(main.current_user, None)

    async def test_non_admin_cannot_read_admin_overview(self):
        with patch.object(main.credits, "is_admin", return_value=False):
            response = await self.client.get("/api/admin/overview")
        self.assertEqual(response.status_code, 403)

    async def test_role_action_reports_admin_guard(self):
        target_id = str(uuid4())
        with patch.object(
            main.credits,
            "set_admin_role",
            side_effect=PermissionError("Accès administrateur requis."),
        ):
            response = await self.client.patch(
                f"/api/admin/users/{target_id}/role",
                json={"is_admin": True},
            )
        self.assertEqual(response.status_code, 403)

    async def test_zero_credit_adjustment_is_rejected_by_request_schema(self):
        target_id = str(uuid4())
        response = await self.client.post(
            f"/api/admin/users/{target_id}/credits",
            json={"delta": 0},
        )
        self.assertEqual(response.status_code, 422)
