from termflix.terminal import center_col, move


def test_move_is_zero_based_and_emits_one_based_ansi():
    assert move(0, 0) == "\033[1;1H"
    assert move(4, 9) == "\033[5;10H"


def test_center_col_centers_text():
    assert center_col("abcd", 10) == 3


def test_center_col_never_negative():
    assert center_col("x" * 50, 10) == 0


def test_center_col_defaults_to_terminal_width(monkeypatch):
    monkeypatch.setattr("termflix.terminal.get_terminal_size", lambda: (20, 5))
    assert center_col("abcd") == 8
