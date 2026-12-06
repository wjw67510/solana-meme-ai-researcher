import unittest

from meme_researcher.security_fallbacks import fetch_goplus_security, fetch_rugcheck_security


class SecurityFallbackTests(unittest.TestCase):
    def test_goplus_evm_complete_report_normalizes_required_fields(self):
        address = "0x123"
        row = {
            "is_honeypot": "0",
            "cannot_buy": "0",
            "cannot_sell_all": "0",
            "is_blacklisted": "0",
            "is_mintable": "0",
            "hidden_owner": "0",
            "can_take_back_ownership": "0",
            "is_open_source": "1",
            "creator_percent": "0.02",
            "holders": [{"percent": "0.01", "is_locked": 0} for _ in range(10)],
            "buy_tax": "0.12",
            "sell_tax": "0.03",
        }

        def fake_get_json(url, timeout=20):
            self.assertIn("/api/v1/token_security/8453", url)
            return {"code": 1, "result": {address: row}}

        result = fetch_goplus_security("base", address, fake_get_json)
        self.assertTrue(result["checked"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["provider"], "GoPlus")
        self.assertEqual(result["normalized"]["creator_percent"], 2.0)
        self.assertEqual(len(result["normalized"]["token_holders_rank"]), 10)
        self.assertEqual(result["normalized"]["buy_tax"], 12.0)
        self.assertEqual(result["normalized"]["sell_tax"], 3.0)

    def test_goplus_partial_response_does_not_become_complete(self):
        address = "0x456"

        def fake_get_json(url, timeout=20):
            return {"code": 1, "result": {address: {"is_honeypot": "0"}}}

        result = fetch_goplus_security("ethereum", address, fake_get_json)
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertIn("token_holders_rank", " ".join(result["missing_fields"]))

    def test_rugcheck_missing_evm_style_fields_stays_partial(self):
        def fake_get_json(url, timeout=20):
            self.assertIn("/v1/tokens/Mint123/report", url)
            return {
                "token": {"mintAuthority": None, "freezeAuthority": None},
                "tokenMeta": {"mutable": False},
                "topHolders": [{"pct": 0.01} for _ in range(10)],
                "risks": [{"name": "Low Liquidity", "level": "warn"}],
                "score_normalised": 28,
                "lpLockedPct": 90,
            }

        result = fetch_rugcheck_security("Mint123", fake_get_json)
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertIn("creatorBalance/creator", result["missing_fields"])
        self.assertTrue(result["risk_flags"])
        self.assertNotIn("is_honeypot", result)

    def test_unsupported_goplus_chain_is_not_checked(self):
        result = fetch_goplus_security("solana", "Mint123", lambda *a, **k: {})
        self.assertFalse(result["checked"])
        self.assertEqual(result["status"], "unsupported_chain")


if __name__ == "__main__":
    unittest.main()
