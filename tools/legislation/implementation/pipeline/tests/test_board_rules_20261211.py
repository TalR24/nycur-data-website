"""Board rules of Dec 11 2026 (cross-tracker ledger X-01, X-05): the seat detector
behind the SOFT check ex_officio_seat_without_record."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from validate_obligations import ex_officio_seats  # noqa: E402

LIST = ("b. Such advisory board shall consist of 11 members as follows: 1. Two members shall be appointed by the mayor; "
        "3. The commissioner of parks and recreation, the commissioner of environmental protection, and the director of "
        "the mayor’s office of animal welfare, or the respective designees of any such commissioner or director, shall be "
        "members of the advisory board;")


def test_membership_list_seat_is_found():
    assert ex_officio_seats(LIST)


def test_explicit_ex_officio_clause_is_found():
    t = ("Such commission shall consist of 26 members appointed by the mayor; and the chair of the commission on human "
         "rights, or such chair's designee, who shall serve as an ex officio member.")
    assert ex_officio_seats(t)


def test_designee_outside_a_membership_passage_is_ignored():
    t = "The commissioner, or such commissioner’s designee, shall post the report on the department's website."
    assert ex_officio_seats(t) == []


def test_deleted_bracket_text_is_ignored():
    t = "[The task force shall consist of the commissioner of buildings, or such commissioner’s designee.]"
    assert ex_officio_seats(t) == []
