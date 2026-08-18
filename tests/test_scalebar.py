import scalebar


def test_nice_length_ft_picks_largest_candidate_under_35_percent():
    assert scalebar.nice_length_ft(3000) == 1000


def test_nice_length_ft_falls_back_to_smallest_candidate_when_width_tiny():
    assert scalebar.nice_length_ft(5) == scalebar.SCALE_BAR_CANDIDATES_FT[0]


def test_nice_length_ft_scales_up_with_width():
    assert scalebar.nice_length_ft(20000) > scalebar.nice_length_ft(2000)
