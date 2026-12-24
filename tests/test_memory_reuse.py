import unittest

from backend.memory import AssetIndexRequest, ReuseEvaluateRequest, decide_reuse


class MemoryReuseTests(unittest.TestCase):
    def test_reusable_asset_requires_explicit_grant_reference(self):
        request = AssetIndexRequest(media_type="image", representation_type="final", rights_status="granted")
        with self.assertRaisesRegex(ValueError, "grant_reference"):
            from backend.memory import index_asset

            index_asset("00000000-0000-0000-0000-000000000001", request)

    def test_exact_reuse_requires_identical_fingerprint(self):
        asset = {"id": "asset", "rights_status": "granted", "exact_request_fingerprint": "same-fingerprint-1234"}
        exact = decide_reuse(asset, ReuseEvaluateRequest(mode="exact", request_fingerprint="same-fingerprint-1234"))
        different = decide_reuse(asset, ReuseEvaluateRequest(mode="exact", request_fingerprint="other-fingerprint-5678"))
        self.assertEqual(exact["status"], "exact")
        self.assertEqual(different["status"], "none")

    def test_compute_requires_identical_declared_model_profile(self):
        asset = {"id": "asset", "rights_status": "granted", "representation_type": "runtime_cache", "model_profile": {"model": "m1", "version": "1"}}
        request = ReuseEvaluateRequest(mode="compute", request_fingerprint="request-12345678", model_profile={"model": "m1", "version": "1"})
        result = decide_reuse(asset, request)
        self.assertEqual(result["status"], "compute_candidate")
        self.assertFalse(result["runtime_execution"])
        request.model_profile = {"model": "m1", "version": "2"}
        self.assertEqual(decide_reuse(asset, request)["status"], "none")

    def test_revoked_asset_never_qualifies(self):
        asset = {"id": "asset", "rights_status": "revoked", "exact_request_fingerprint": "same-fingerprint-1234"}
        result = decide_reuse(asset, ReuseEvaluateRequest(mode="exact", request_fingerprint="same-fingerprint-1234"))
        self.assertEqual(result["status"], "none")
        self.assertTrue(result["generation_fallback"])


if __name__ == "__main__":
    unittest.main()
