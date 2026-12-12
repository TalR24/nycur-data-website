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


def test_board_procedure_pattern():
    from validate_obligations import BOARD_PROCEDURE
    assert BOARD_PROCEDURE.search("In the event of a vacancy during the term of an appointed member, a successor shall be selected in the same manner as the original appointment.")
    assert BOARD_PROCEDURE.search("Any vacancies in the membership of the task force shall be filled in the same manner as the original appointment.")
    assert BOARD_PROCEDURE.search("At its first meeting, the commission shall select a chair from among its members by majority vote.")
    assert not BOARD_PROCEDURE.search("The commissioner, or the commissioner's designee, shall serve as chair of the task force.")
    assert not BOARD_PROCEDURE.search("The task force shall submit a report to the mayor and the speaker.")


def test_board_tenure_clause_is_procedure():
    from validate_obligations import BOARD_PROCEDURE
    assert BOARD_PROCEDURE.search("No member of the board shall be removed or required to step down due to reaching 25 years of age.")
