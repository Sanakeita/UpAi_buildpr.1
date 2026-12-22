import unittest

from backend.credits import PACK_AMOUNTS_USD, PACK_CREDITS_PER_USD, pack_credits, pack_tier


class CreditPackTests(unittest.TestCase):
    def test_pack_amounts_and_credit_conversion_match_upai_calculator(self):
        expected = (5, 9, 13, 17, 20, 21, *range(25, 198, 4), 200)
        self.assertEqual(PACK_AMOUNTS_USD, expected)
        self.assertEqual(PACK_CREDITS_PER_USD, 7)
        for amount in expected:
            with self.subTest(amount=amount):
                self.assertEqual(pack_credits(amount), amount * 7)

    def test_pack_tiers_match_calculator_boundaries(self):
        self.assertEqual(pack_tier(5), "basic")
        self.assertEqual(pack_tier(17), "basic")
        self.assertEqual(pack_tier(20), "creator")
        self.assertEqual(pack_tier(97), "creator")
        self.assertEqual(pack_tier(101), "ultimate")
        self.assertIsNone(pack_tier(4))
        self.assertIsNone(pack_credits(4))


if __name__ == "__main__":
    unittest.main()
