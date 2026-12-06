import tempfile
import unittest
from pathlib import Path

from meme_researcher.solana_launch_stream import (
    PUMP_PROGRAM,
    METEORA_DBC_PROGRAM,
    HEAVEN_PROGRAM,
    RAYDIUM_LAUNCHLAB_PROGRAM,
    _launch_kind,
    _token_mints,
    extract_launches,
    record_launches,
    _load,
    _save,
)


class SolanaLaunchStreamTests(unittest.TestCase):
    def test_detects_pump_create_and_raydium_initialize_logs(self):
        self.assertEqual(_launch_kind(PUMP_PROGRAM, ["Program log: Instruction: CreateV2"]), "Pump.fun")
        self.assertEqual(_launch_kind(RAYDIUM_LAUNCHLAB_PROGRAM, ["Program log: Instruction: Initialize"]), "Raydium LaunchLab")
        self.assertEqual(_launch_kind(METEORA_DBC_PROGRAM, ["Program log: Instruction: initialize_virtual_pool_with_token2022"]), "Meteora DBC")
        self.assertEqual(_launch_kind(HEAVEN_PROGRAM, ["Program log: Instruction: create_standard_liquidity_pool"]), "Heaven")
        self.assertEqual(_launch_kind(HEAVEN_PROGRAM, ["Program log: Instruction: CreateStandardLiquidityPool"]), "Heaven")
        self.assertIsNone(_launch_kind(PUMP_PROGRAM, ["Program log: Instruction: Buy"]))

    def test_only_new_token_mints_from_post_balances_are_extracted(self):
        tx = {"meta": {
            "preTokenBalances": [{"mint": "ExistingMint"}],
            "postTokenBalances": [{"mint": "ExistingMint"}, {"mint": "NewMint"}],
        }}
        self.assertEqual(_token_mints(tx), ["NewMint"])

    def test_pump_create_uses_documented_first_instruction_account_when_no_balance(self):
        from meme_researcher.solana_launch_stream import _token_mints
        tx = {"transaction": {"message": {
            "accountKeys": ["MintFromCreate", PUMP_PROGRAM],
            "instructions": [{"programIdIndex": 1, "accounts": [0, 1]}],
        }}, "meta": {"preTokenBalances": [], "postTokenBalances": []}}
        self.assertEqual(_token_mints(tx, PUMP_PROGRAM), ["MintFromCreate"])

    def test_extract_launches_reads_transaction_and_marks_pending_verification(self):
        def fake_rpc(method, params):
            self.assertEqual(method, "getTransaction")
            return {"slot": 123, "blockTime": 1790000000, "meta": {
                "err": None,
                "logMessages": ["Program log: Instruction: CreateV2"],
                "preTokenBalances": [],
                "postTokenBalances": [{"mint": "MintABC"}],
            }}

        rows = extract_launches("sig123", PUMP_PROGRAM, rpc_call=fake_rpc)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["token_address"], "MintABC")
        self.assertEqual(rows[0]["launchpad"], "Pump.fun")
        self.assertEqual(rows[0]["verification_status"], "awaiting_market_and_security_checks")

    def test_jupiter_studio_suffix_is_attributed_without_guessing_other_dbc_tokens(self):
        def fake_rpc(method, params):
            return {"slot": 321, "blockTime": 1790000000, "meta": {
                "err": None,
                "logMessages": ["Program log: Instruction: initialize_virtual_pool_with_spl_token"],
                "preTokenBalances": [],
                "postTokenBalances": [{"mint": "MintWithSuffixjups"}],
            }}
        rows = extract_launches("sigjups", METEORA_DBC_PROGRAM, rpc_call=fake_rpc)
        self.assertEqual(rows[0]["launchpad"], "Jupiter Studio")

    def test_event_ledger_deduplicates_and_persists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.json"
            state = {}
            row = {"launchpad": "Pump.fun", "token_address": "MintABC", "discovered_at": 1790000000}
            self.assertEqual(record_launches(state, [row, row]), 1)
            _save(path, state)
            loaded = _load(path)
            self.assertEqual(len(loaded["events"]), 1)
            self.assertEqual(record_launches(loaded, [row]), 0)


if __name__ == "__main__":
    unittest.main()
