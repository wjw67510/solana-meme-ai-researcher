import json

from meme_researcher.pump_fun_stream import SignatureDeduper, extract_logs_notification


def test_signature_deduper_is_bounded_and_rejects_duplicates():
    deduper = SignatureDeduper(max_size=2)
    assert deduper.add("a") is True
    assert deduper.add("a") is False
    assert deduper.add("b") is True
    assert deduper.add("c") is True
    assert deduper.add("a") is True  # oldest signature was evicted


def test_extract_logs_notification_returns_signature_slot_and_logs():
    payload = {
        "jsonrpc": "2.0",
        "method": "logsNotification",
        "params": {
            "result": {
                "context": {"slot": 123},
                "value": {"signature": "sig", "err": None, "logs": ["Program data: AAA="]},
            },
            "subscription": 7,
        },
    }
    parsed = extract_logs_notification(json.dumps(payload))
    assert parsed == {
        "signature": "sig",
        "slot": 123,
        "logs": ["Program data: AAA="],
        "err": None,
    }


def test_extract_logs_notification_rejects_unrelated_or_malformed_payloads():
    assert extract_logs_notification('{"method":"slotNotification"}') is None
    assert extract_logs_notification("{") is None
    assert extract_logs_notification({"method": "logsNotification", "params": {}}) is None
