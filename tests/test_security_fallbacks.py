import unittest
import base64
import os
from unittest.mock import patch

from meme_researcher.ave import summarize_contract_risk
from meme_researcher.security_fallbacks import fetch_goplus_security, fetch_goplus_solana_security, fetch_rugcheck_security, fetch_honeypot_is_security, fetch_solana_mint_authority_rpc


class SecurityFallbackTests(unittest.TestCase):

    def test_ave_unknown_minus_one_honeypot_is_not_complete(self):
        row = {
            "is_honeypot": -1, "cannot_buy": 0, "cannot_sell_all": 0,
            "has_black_method": 0, "has_mint_method": 0, "hidden_owner": 0,
            "can_take_back_ownership": 0, "creator_percent": 0,
            "token_holders_rank": [{"percent": 0.01} for _ in range(10)],
            "err_code": 0,
        }
        result = summarize_contract_risk(row)
        self.assertFalse(result["ave_security_complete"])
        self.assertIn("is_honeypot", result["ave_security_missing_fields"])

    def test_ave_explicit_high_risk_category_is_preserved_as_flag(self):
        row = {
            "is_honeypot": 0, "cannot_buy": 0, "cannot_sell_all": 0,
            "has_black_method": 0, "has_mint_method": 0, "hidden_owner": 0,
            "can_take_back_ownership": 0, "creator_percent": 0,
            "token_holders_rank": [{"percent": 0.01} for _ in range(10)],
            "risk_level": "high", "risk_score": 88, "err_code": 0,
        }
        result = summarize_contract_risk(row)
        self.assertTrue(any("明确标记为高风险" in flag for flag in result["ave_risk_flags"]))
        self.assertEqual(result["ave_risk_score"], 88)
    def test_solana_rpc_mirror_parses_active_mint_authority(self):
        raw = bytearray(82)
        raw[0:4] = (1).to_bytes(4, "little")
        raw[4:36] = bytes([7]) * 32
        raw[46:50] = (0).to_bytes(4, "little")
        encoded = base64.b64encode(bytes(raw)).decode("ascii")
        calls = []

        def fake_post_json(url, payload, timeout=15):
            calls.append(url)
            if "first.example" in url:
                raise RuntimeError("primary unavailable")
            return {"result": {"value": {
                "owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                "data": [encoded, "base64"],
            }}}

        result = fetch_solana_mint_authority_rpc(
            "MintAddress", fake_post_json, ["https://first.example", "https://mirror.example"]
        )
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertFalse(result["mint_authority_revoked"])
        self.assertTrue(result["freeze_authority_revoked"])
        self.assertEqual(len(calls), 2)
        self.assertTrue(result["risk_flags"])

    def test_token2022_rpc_decodes_dangerous_mint_extensions(self):
        raw = bytearray(166)
        raw[165] = 1  # Token-2022 Mint account type
        extensions = [
            (12, bytes([9]) * 32),  # PermanentDelegate
            (6, bytes([2])),        # DefaultAccountState = Frozen
            (14, bytes([8]) * 64),  # TransferHook
        ]
        for extension_type, payload in extensions:
            raw.extend(extension_type.to_bytes(2, "little"))
            raw.extend(len(payload).to_bytes(2, "little"))
            raw.extend(payload)
        encoded = base64.b64encode(bytes(raw)).decode("ascii")
        owner = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
        result = fetch_solana_mint_authority_rpc(
            "Mint2022",
            lambda url, payload, timeout=15: {"result": {"value": {
                "owner": owner, "data": [encoded, "base64"],
            }}},
            ["https://mirror.example"],
        )
        self.assertTrue(result["checked"])
        self.assertEqual(result["token_program_kind"], "Token-2022")
        self.assertTrue(result["token_2022_extensions_checked"])
        self.assertEqual(
            [item["name"] for item in result["token_2022_extensions"]],
            ["PermanentDelegate", "DefaultAccountState", "TransferHook"],
        )
        self.assertEqual(len(result["risk_flags"]), 3)

    def test_unknown_token2022_extension_is_reported_as_risk(self):
        from meme_researcher.security_fallbacks import _decode_token_2022_mint_extensions
        raw = bytearray(166)
        raw[165] = 1
        raw.extend((65000).to_bytes(2, "little"))
        raw.extend((2).to_bytes(2, "little"))
        raw.extend(b"??")
        result = _decode_token_2022_mint_extensions(bytes(raw))
        self.assertEqual(result["unknown_extension_types"], [65000])
        self.assertTrue(any("未知扩展类型 65000" in flag for flag in result["risk_flags"]))

    def test_token2022_rpc_rejects_malformed_extension_length(self):
        raw = bytearray(166)
        raw[165] = 1
        raw.extend((12).to_bytes(2, "little"))
        raw.extend((64).to_bytes(2, "little"))
        raw.extend(bytes([1]) * 32)
        encoded = base64.b64encode(bytes(raw)).decode("ascii")
        owner = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
        result = fetch_solana_mint_authority_rpc(
            "MintMalformed2022",
            lambda url, payload, timeout=15: {"result": {"value": {
                "owner": owner, "data": [encoded, "base64"],
            }}},
            ["https://mirror.example"],
        )
        self.assertFalse(result["checked"])
        self.assertEqual(result["status"], "unavailable")

    def test_solana_rpc_mirror_rejects_non_token_program_owner(self):
        raw = base64.b64encode(bytes(82)).decode("ascii")
        result = fetch_solana_mint_authority_rpc(
            "MintAddress",
            lambda url, payload, timeout=15: {"result": {"value": {
                "owner": "NotATokenProgram",
                "data": [raw, "base64"],
            }}},
            ["https://mirror.example"],
        )
        self.assertFalse(result["checked"])
        self.assertEqual(result["status"], "unavailable")



    def test_goplus_evm_rejects_single_unrelated_contract_result(self):
        address = "0x1234567890abcdef"
        row = {"is_open_source": "1"}
        with self.assertRaisesRegex(RuntimeError, "exact contract address"):
            fetch_goplus_security(
                "base", address,
                lambda url, timeout=20: {"code": 1, "result": {"0xdeadbeef": row}},
            )

    def test_goplus_evm_matches_contract_address_case_insensitively(self):
        address = "0xAbCdEf123456"
        row = {"is_honeypot": "0", "is_open_source": "0"}
        result = fetch_goplus_security(
            "base", address,
            lambda url, timeout=20: {"code": 1, "result": {address.lower(): row}},
        )
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertTrue(any("未验证合约源码" in flag for flag in result["raw_risk_flags"]))

    def test_goplus_solana_rejects_single_unrelated_mint_result(self):
        address = "MintCaseSensitive123"
        row = {"is_open_source": "1"}
        with patch.dict(os.environ, {"GOPLUS_API_KEY": "test-goplus-key"}):
            with self.assertRaisesRegex(RuntimeError, "exact mint"):
                fetch_goplus_solana_security(
                    address,
                    lambda url, timeout=20, headers=None: {"code": 1, "result": {"OtherMint": row}},
                )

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
            "is_proxy": "1",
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
        self.assertEqual(result["normalized"]["is_proxy"], "1")

    def test_goplus_integer_zero_open_source_is_flagged(self):
        address = "0xclosedsource"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": 0,
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(10)],
        }
        result = fetch_goplus_security(
            "base", address,
            lambda url, timeout=20: {"code": 1, "result": {address: row}},
        )
        self.assertTrue(any("未验证合约源码" in flag for flag in result["raw_risk_flags"]))

    def test_goplus_missing_lp_holder_rows_remain_unknown(self):
        address = "0xno-lp-data"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(10)],
        }
        result = fetch_goplus_security(
            "base", address,
            lambda url, timeout=20: {"code": 1, "result": {address: row}},
        )
        self.assertIsNone(result["normalized"]["lp_holder_analysis"])

    def test_goplus_lp_holder_lock_coverage_is_reported_without_assuming_missing_is_unlocked(self):
        address = "0xlp123"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.02",
            "holders": [{"percent": "0.01"} for _ in range(10)],
            "lp_holders": [
                {"percent": "0.20", "is_locked": 1},
                {"percent": "0.10", "is_locked": 0},
                {"percent": "0.05"},
            ],
        }
        result = fetch_goplus_security(
            "base", address,
            lambda url, timeout=20: {"code": 1, "result": {address: row}},
        )
        analysis = result["normalized"]["lp_holder_analysis"]
        self.assertEqual(analysis["rows"], 3)
        self.assertAlmostEqual(analysis["lp_share_pct"], 35.0)
        self.assertAlmostEqual(analysis["observed_locked_lp_share_pct"], 20.0)
        self.assertIsNone(analysis["locked_lp_share_pct"])
        self.assertEqual(analysis["lock_coverage_rows"], 2)
        self.assertFalse(analysis["lock_coverage_complete"])
        self.assertIn("不代表锁仓合约", analysis["note"])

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

    def test_rugcheck_active_authorities_and_mutable_metadata_are_explicit_risks(self):
        def fake_get_json(url, timeout=20):
            return {
                "token": {"mintAuthority": "MintAuth111", "freezeAuthority": "FreezeAuth222"},
                "tokenMeta": {"mutable": True},
                "topHolders": [{"pct": 0.01} for _ in range(10)],
                "creatorBalance": "100",
                "risks": [],
                "lpLockedPct": 65,
            }
        result = fetch_rugcheck_security("MintRisk123", fake_get_json)
        self.assertFalse(result["mint_authority_revoked"])
        self.assertFalse(result["freeze_authority_revoked"])
        self.assertTrue(result["metadata_mutable"])
        self.assertTrue(any("Mint Authority" in flag for flag in result["risk_flags"]))
        self.assertTrue(any("Freeze Authority" in flag for flag in result["risk_flags"]))
        self.assertTrue(any("Metadata" in flag for flag in result["risk_flags"]))
        self.assertEqual(result["lp_locked_pct"], 65)

    def test_rugcheck_missing_authority_keys_remain_unknown_not_revoked(self):
        def fake_get_json(url, timeout=20):
            return {
                "token": {},
                "tokenMeta": {},
                "topHolders": [{"pct": 0.01} for _ in range(10)],
                "creatorBalance": "0",
                "risks": [],
            }
        result = fetch_rugcheck_security("MintUnknown123", fake_get_json)
        self.assertIsNone(result["mint_authority_revoked"])
        self.assertIsNone(result["freeze_authority_revoked"])
        self.assertIn("token.mintAuthority", result["missing_fields"])
        self.assertIn("token.freezeAuthority", result["missing_fields"])

    def test_rugcheck_string_true_metadata_mutability_is_flagged(self):
        def fake_get_json(url, timeout=20):
            return {
                "token": {"mintAuthority": None, "freezeAuthority": None},
                "tokenMeta": {"mutable": "true"},
                "topHolders": [{"pct": 0.01} for _ in range(10)],
                "creatorBalance": "0",
                "risks": [],
            }
        result = fetch_rugcheck_security("MintMutable123", fake_get_json)
        self.assertTrue(any("Metadata" in flag for flag in result["risk_flags"]))

    def test_rugcheck_revoked_authorities_are_not_flagged(self):
        def fake_get_json(url, timeout=20):
            return {
                "token": {"mintAuthority": None, "freezeAuthority": None},
                "tokenMeta": {"mutable": False},
                "topHolders": [{"pct": 0.01} for _ in range(10)],
                "creatorBalance": "0",
                "risks": [],
            }
        result = fetch_rugcheck_security("MintSafe123", fake_get_json)
        self.assertTrue(result["mint_authority_revoked"])
        self.assertTrue(result["freeze_authority_revoked"])
        self.assertEqual(result["risk_flags"], [])

    def test_unsupported_goplus_chain_is_not_checked(self):
        result = fetch_goplus_security("solana", "Mint123", lambda *a, **k: {})
        self.assertFalse(result["checked"])
        self.assertEqual(result["status"], "unsupported_chain")

    def test_goplus_solana_beta_stays_unconfigured_without_bearer_key(self):
        with patch.dict(os.environ, {}, clear=True):
            result = fetch_goplus_solana_security("MintNoKey", lambda *a, **k: self.fail("must not call without key"))
        self.assertFalse(result["checked"])
        self.assertEqual(result["status"], "not_configured")
        self.assertIn("GOPLUS_API_KEY", result["missing_fields"][0])

    def test_goplus_solana_beta_keeps_buy_sell_and_honeypot_unknown(self):
        address = "MintBeta123"
        row = {
            "metadata_mutable": {"status": 1},
            "mintable": {"status": 1},
            "freezable": {"status": 0},
            "closable": {"status": 0},
            "non_transferable": 0,
            "default_account_state": 1,
            "transfer_fee": 0,
            "transfer_hook": 0,
            "transfer_fee_upgradable": {"status": 0},
            "default_account_state_upgradable": {"status": 0},
            "balance_mutable_authority": {"status": 0},
            "transfer_hook_upgradable": {"status": 0},
            "blacklist": {"status": 0},
            "selfdestruct": {"status": 0},
            "approval_abuse": {"status": 0},
            "is_proxy": 0,
            "is_open_source": 1,
            "creator": "Creator111",
            "owner": "Owner111",
            "privilege_withdraw": 0,
            "withdraw_missing": 0,
            "holders": [{"percent": 0.01, "account": f"holder{i}"} for i in range(10)],
        }

        def fake_get_json(url, timeout=20, headers=None):
            self.assertIn("/api/v1/solana/token_security", url)
            self.assertIn("MintBeta123", url)
            self.assertEqual(headers, {"Authorization": "Bearer test-goplus-key"})
            return {"code": 1, "result": {address: row}}

        with patch.dict(os.environ, {"GOPLUS_API_KEY": "test-goplus-key"}):
            result = fetch_goplus_solana_security(address, fake_get_json)
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["provider"], "GoPlusSolanaBeta")
        self.assertEqual(result["top_holders"][0]["percent"], 1.0)
        self.assertTrue(any("mintable" in flag for flag in result["risk_flags"]))
        self.assertIn("Solana 实际买入/卖出模拟检查", result["missing_fields"])
        self.assertIn("Solana honeypot 行为检查", result["missing_fields"])
        self.assertNotIn("is_honeypot", result.get("fields", {}))


    def test_honeypot_is_evm_simulation_is_supplemental_not_complete(self):
        address = "0xabc123"
        def fake_get_json(url, timeout=20):
            self.assertIn("/v2/IsHoneypot", url)
            self.assertIn("chainID=56", url)
            self.assertIn("pair=0xpair", url)
            return {
                "honeypotResult": {"isHoneypot": True, "honeypotReason": "sell blocked"},
                "simulationResult": {"buyTax": 2.0, "sellTax": 18.0, "buyGas": "100000", "sellGas": "120000"},
                "simulationSuccess": True,
                "summary": {"risk": "honeypot", "riskLevel": 95,
                            "flags": [{"flag": "BLOCKED", "description": "Transfers blocked"}]},
                "contractCode": {"openSource": True, "isProxy": False},
                "holderAnalysis": {"holders": "4", "failed": "1", "successful": "3"},
            }
        result = fetch_honeypot_is_security("bsc", address, fake_get_json, "0xpair")
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertTrue(result["is_honeypot"])
        self.assertEqual(result["risk_level"], 95)
        self.assertTrue(any("Honeypot" in flag for flag in result["risk_flags"]))
        self.assertTrue(any("卖出测试失败" in flag for flag in result["risk_flags"]))
        self.assertTrue(any("持有人集中度" in field for field in result["missing_fields"]))

    def test_honeypot_is_reads_documented_summary_flags_and_failed_simulation(self):
        def fake_get_json(url, timeout=20):
            return {
                "summary": {"risk": "high", "riskLevel": 72,
                            "flags": [{"flag": "CLOSED_SOURCE", "description": "Source unavailable"}]},
                "simulationSuccess": False,
                "simulationError": "Insufficient liquidity",
                "honeypotResult": {"isHoneypot": False},
                "contractCode": {"openSource": False, "isProxy": True, "hasProxyCalls": True},
            }
        result = fetch_honeypot_is_security("base", "0xdef", fake_get_json)
        self.assertFalse(result["complete"])
        self.assertFalse(result["simulation_success"])
        self.assertEqual(result["risk_level"], 72)
        self.assertTrue(any("Source unavailable" in flag for flag in result["risk_flags"]))
        self.assertTrue(any("模拟失败" in flag for flag in result["risk_flags"]))
        self.assertIn("实际买卖模拟未成功", result["missing_fields"])

    def test_honeypot_is_unsupported_chain_stays_unknown(self):
        result = fetch_honeypot_is_security("solana", "Mint123", lambda *a, **k: {})
        self.assertFalse(result["checked"])
        self.assertFalse(result["complete"])


    def test_goplus_rejects_boolean_and_out_of_range_creator_ratio_before_conversion(self):
        for raw in (False, True, "1.01", -0.01, "NaN", "unknown"):
            with self.subTest(raw=raw):
                address = "0xcreator-invalid"
                row = {
                    "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
                    "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
                    "can_take_back_ownership": "0", "is_open_source": "1",
                    "creator_percent": raw,
                    "holders": [{"percent": "0.01"} for _ in range(10)],
                }
                result = fetch_goplus_security("base", address, lambda url, timeout=20: {
                    "code": 1, "result": {address: row}
                })
                self.assertFalse(result["complete"])
                self.assertIsNone(result["normalized"]["creator_percent"])
                self.assertTrue(any("creator_percent" in item for item in result["missing_fields"]))

    def test_goplus_invalid_lp_percentage_invalidates_aggregate_lock_coverage(self):
        address = "0xlp-invalid"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(10)],
            "lp_holders": [
                {"percent": "0.95", "is_locked": 1},
                {"percent": "unknown", "is_locked": 0},
            ],
        }
        result = fetch_goplus_security("base", address, lambda url, timeout=20: {
            "code": 1, "result": {address: row}
        })
        analysis = result["normalized"]["lp_holder_analysis"]
        self.assertFalse(analysis["lock_coverage_complete"])
        self.assertEqual(analysis["invalid_percentage_rows"], 1)
        self.assertIsNone(analysis["locked_lp_share_pct"])

    def test_goplus_invalid_top_holder_percentage_prevents_complete_report(self):
        address = "0xholder-invalid"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "unknown"}] + [{"percent": "0.01"} for _ in range(9)],
        }
        result = fetch_goplus_security("base", address, lambda url, timeout=20: {
            "code": 1, "result": {address: row}
        })
        self.assertFalse(result["complete"])
        self.assertIsNone(result["normalized"]["token_holders_rank"][0]["percent"])
        self.assertIn("token_holders_rank.percent", result["normalized"]["invalid_fields"])



    def test_goplus_short_valid_holder_list_is_incomplete_not_malformed(self):
        address = "0xshort-valid-holders"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(5)],
        }
        result = fetch_goplus_security(
            "base", address,
            lambda url, timeout=20: {"code": 1, "result": {address: row}},
        )
        self.assertTrue(result["checked"])
        self.assertFalse(result["complete"])
        self.assertIn("token_holders_rank", " ".join(result["missing_fields"]))
        self.assertNotIn("token_holders_rank.percent", result["normalized"]["invalid_fields"])

    def test_goplus_short_holder_list_with_malformed_row_remains_invalid(self):
        address = "0xshort-invalid-holders"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(4)] + [{"percent": "unknown"}],
        }
        result = fetch_goplus_security(
            "base", address,
            lambda url, timeout=20: {"code": 1, "result": {address: row}},
        )
        self.assertFalse(result["complete"])
        self.assertIn("token_holders_rank.percent", result["normalized"]["invalid_fields"])


    def test_goplus_unknown_lp_lock_state_cannot_count_as_covered(self):
        address = "0xlp-unknown-lock"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(10)],
            "lp_holders": [
                {"percent": "0.95", "is_locked": "1"},
                {"percent": "0.05", "is_locked": "unknown"},
            ],
        }
        result = fetch_goplus_security("base", address, lambda url, timeout=20: {
            "code": 1, "result": {address: row}
        })
        analysis = result["normalized"]["lp_holder_analysis"]
        self.assertFalse(analysis["lock_coverage_complete"])
        self.assertEqual(analysis["invalid_lock_state_rows"], 1)
        self.assertIsNone(analysis["locked_lp_share_pct"])

    def test_goplus_undocumented_lp_lock_encodings_remain_unknown(self):
        # Official GoPlus response docs define only 1=true and 0=false.
        # Decimal strings, floats and generic truthy words must not expand coverage.
        for raw_lock in ("1.0", "0.0", "true", "yes", 1.0, 0.0):
            with self.subTest(raw_lock=raw_lock):
                address = "0xlp-undocumented-lock"
                row = {
                    "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
                    "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
                    "can_take_back_ownership": "0", "is_open_source": "1",
                    "creator_percent": "0.01",
                    "holders": [{"percent": "0.01"} for _ in range(10)],
                    "lp_holders": [
                        {"percent": "0.95", "is_locked": "1"},
                        {"percent": "0.05", "is_locked": raw_lock},
                    ],
                }
                result = fetch_goplus_security("base", address, lambda url, timeout=20: {
                    "code": 1, "result": {address: row}
                })
                analysis = result["normalized"]["lp_holder_analysis"]
                self.assertFalse(analysis["lock_coverage_complete"])
                self.assertEqual(analysis["invalid_lock_state_rows"], 1)
                self.assertIsNone(analysis["locked_lp_share_pct"])


    def test_goplus_lp_holder_aggregate_above_100_percent_is_incomplete(self):
        address = "0xlp-overallocated"
        row = {
            "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0",
            "is_blacklisted": "0", "is_mintable": "0", "hidden_owner": "0",
            "can_take_back_ownership": "0", "is_open_source": "1",
            "creator_percent": "0.01",
            "holders": [{"percent": "0.01"} for _ in range(10)],
            "lp_holders": [
                {"percent": "0.95", "is_locked": "1"},
                {"percent": "0.80", "is_locked": "0"},
            ],
        }
        result = fetch_goplus_security("base", address, lambda url, timeout=20: {
            "code": 1, "result": {address: row}
        })
        analysis = result["normalized"]["lp_holder_analysis"]
        self.assertTrue(analysis["invalid_aggregate_total"])
        self.assertFalse(analysis["lock_coverage_complete"])
        self.assertIsNone(analysis["locked_lp_share_pct"])

if __name__ == "__main__":
    unittest.main()