from bet321.sombra import outcome


def test_outcome_win_loss_void_and_pending():
    row = {"stat": "pr", "lado": "over", "linea": "24.5"}
    assert outcome(row, {"pts": 20, "reb": 6}, True) == ("win", "26")
    assert outcome(row | {"lado": "under"}, {"pts": 20, "reb": 6}, True) == ("loss", "26")
    assert outcome(row, None, True) == ("void", "")  # acabó y no jugó
    assert outcome(row, None, False) == ("", "")  # aún no se sabe
