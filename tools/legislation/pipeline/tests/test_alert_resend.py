"""A monthly alert run in which every send fails must not mark its items as announced (Dec 26 2026)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import send_alerts  # noqa: E402


def test_all_sends_failed():
    assert send_alerts.all_sends_failed(0, 3)
    assert not send_alerts.all_sends_failed(2, 1)     # a partial failure still saves state, so nobody gets a second copy
    assert not send_alerts.all_sends_failed(0, 0)     # nothing to send is not a failure


def test_state_is_not_written_when_every_send_fails():
    src = Path(send_alerts.__file__).read_text()
    guard = src.index("all_sends_failed(sent, failed):")
    assert guard < src.index("alert_engine.write_state(state_path, state)")
    assert "sys.exit(1)" in src[guard:guard + 500]


if __name__ == "__main__":
    test_all_sends_failed()
    test_state_is_not_written_when_every_send_fails()
    print("2 passed, 0 failed")
