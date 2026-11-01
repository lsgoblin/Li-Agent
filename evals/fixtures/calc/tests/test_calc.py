from calc import sum_to


def test_sum():
    assert sum_to(5) == 15


def test_zero():
    assert sum_to(0) == 0
