import unittest
from unittest.mock import patch

from meme_researcher.public_security import fetch_public_security


class PublicSecurityTests(unittest.TestCase):
    def test_solana_rugcheck_maps_authority_holders_and_insider_risks(self):
        payload = {
            "token": {"mintAuthority": "MintAuth", "freezeAuthority": None, "supply": 1000},
            "creatorBalance": 50,
            "topHolders": [{"pct": 3.0} for _ in range(10)],
            "risks": [{"name": "Mutable Metadata", "level": "warn"}],
            "insiderNetworks": [{"type": "trade"}],
            "score_normalised": 32,
        }
        with patch("meme_researcher.public_security._get_json", return_value=payload):
            result = fetch_public_security("Mint111", "solana")
        self.assertEqual(result["public_security_source"], "RugCheck")
        self.assertTrue(result["public_security_checked"])
        self.assertEqual(result["public_creator_percent"], 5.0)
        self.assertEqual(result["public_top10_holder_percent"], 30.0)
        self.assertTrue(result["public_mint_authority_present"])
        self.assertEqual(result["public_insider_networks"], 1)
        self.assertFalse(result["public_security_complete"])

    def test_evm_honeypot_true_is_flagged_but_not_marked_complete(self):
        payload = {
            "summary": {"risk": "honeypot", "riskLevel": 100, "flags": [{"flag": "high_fail_rate"}]},
            "honeypotResult": {"isHoneypot": True},
            "simulationSuccess": False,
            "contractCode": {"openSource": False, "isProxy": True},
        }
        with patch("meme_researcher.public_security._get_json", return_value=payload):
            result = fetch_public_security("0xToken", "base")
        self.assertEqual(result["public_security_source"], "Honeypot.is")
        self.assertTrue(result["public_honeypot"])
        self.assertTrue(any("蜜罐" in x for x in result["public_security_flags"]))
        self.assertTrue(any("模拟未成功" in x for x in result["public_security_flags"]))
        self.assertFalse(result["public_security_complete"])

    def test_unsupported_chain_is_explicitly_unknown(self):
        result = fetch_public_security("addr", "unknown-chain")
        self.assertFalse(result["public_security_checked"])
        self.assertIsNone(result["public_security_source"])


if __name__ == "__main__":
    unittest.main()
