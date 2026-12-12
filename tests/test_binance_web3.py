import unittest
from unittest.mock import patch

from meme_researcher.binance_web3 import (
    AUDIT_URL,
    CHAIN_IDS,
    BinanceWeb3Error,
    INFLOW_URL,
    RANK_URL,
    discover_homepage_tokens,
)


class BinanceWeb3DiscoveryTests(unittest.TestCase):
    def test_supported_chain_ids_match_official_skill(self):
        self.assertEqual(CHAIN_IDS, {"solana": "CT_501", "bsc": "56", "base": "8453"})

    def test_homepage_boards_normalize_and_merge_exact_token(self):
        calls = []

        def fake_request(url, body):
            calls.append((url, body))
            if url == AUDIT_URL:
                return {"hasResult": True, "isSupported": True, "riskLevelEnum": "HIGH", "riskLevel": 4, "extraInfo": {"buyTax": "0", "sellTax": "12", "isVerified": False}, "riskItems": [{"name": "Trade Risk", "details": [{"title": "Sell restriction", "isHit": True, "riskType": "RISK"}]}]}
            if url == INFLOW_URL:
                return [{
                    "ca": "So11111111111111111111111111111111111111112",
                    "tokenName": "Wrapped SOL", "tokenName": "Wrapped SOL",
                    "tokenRiskLevel": 1, "inflow": 1250, "traders": 4,
                    "launchTime": 1760000000000,
                }]
            return {"tokens": [{
                "contractAddress": "So11111111111111111111111111111111111111112",
                "symbol": "SOL", "name": "Wrapped SOL",
                "price": "150", "marketCap": "1000000", "liquidity": "50000",
                "volume": "25000", "percentChange5m": "3.2",
                "holders": "500", "launchTime": 1760000000000,
            }]}

        rows, errors = discover_homepage_tokens(
            chains=("solana",), limit=10, request_fn=fake_request
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["token_address"], "So11111111111111111111111111111111111111112")
        self.assertIn("trending_5m", rows[0]["binance_web3_boards"])
        self.assertIn("newest_launches", rows[0]["binance_web3_boards"])
        self.assertIn("volume_5m", rows[0]["binance_web3_boards"])
        self.assertIn("smart_money_inflow_5m", rows[0]["binance_web3_boards"])
        self.assertEqual(rows[0]["binance_web3_smart_money_inflow_usd"], 1250)
        self.assertEqual(rows[0]["price_change_5m_pct"], 3.2)
        self.assertEqual(rows[0]["binance_web3_audit_status"], "complete")
        self.assertEqual(rows[0]["binance_web3_audit_risk_num"], 4)
        self.assertFalse(rows[0]["binance_web3_contract_verified"])
        self.assertTrue(any("Sell restriction" in flag for flag in rows[0]["risk_flags"]))
        self.assertTrue(any("卖税超过10%" in flag for flag in rows[0]["risk_flags"]))
        self.assertEqual(rows[0]["volume_5m_usd"], 25000)
        self.assertIsNone(rows[0]["volume_24h_usd"])
        self.assertEqual(len(calls), 8)
        self.assertTrue(all(body.get("period") == 20 for url, body in calls if url == RANK_URL))
        launch_calls = [(url, body) for url, body in calls if url.endswith("/token/pulse/rank/list/ai")]
        self.assertEqual({body["rankType"] for _, body in launch_calls}, {10, 20, 30})
        self.assertTrue(all(body["tokenAgeMax"] == 720 for _, body in launch_calls))
        self.assertTrue(all("liquidityMin" not in body for _, body in launch_calls))

    def test_token_age_minutes_are_not_misread_as_epoch_timestamp(self):
        from meme_researcher.binance_web3 import _normalize
        row = _normalize({
            "contractAddress": "So11111111111111111111111111111111111111112",
            "tokenAge": 30,
        }, "trending_5m", "solana")
        self.assertEqual(row["token_age_hours"], 0.5)
        self.assertIsNone(row["binance_launch_time_ms"])
        zero_age = _normalize({
            "contractAddress": "So11111111111111111111111111111111111111112",
            "tokenAge": 0,
        }, "trending_5m", "solana")
        self.assertEqual(zero_age["token_age_hours"], 0.0)

    def test_provider_failure_is_isolated_and_reported(self):
        def fake_request(url, body):
            raise BinanceWeb3Error("temporary outage")
        rows, errors = discover_homepage_tokens(
            chains=("solana",), limit=5, request_fn=fake_request
        )
        self.assertEqual(rows, [])
        self.assertEqual(len(errors), 7)
        self.assertTrue(all("Binance Web3" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
