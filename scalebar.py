SCALE_BAR_CANDIDATES_FT = [10, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000, 20000]


def nice_length_ft(width_ft):
    """Pick a round scale-bar length (feet) that's a reasonable fraction of the
    image's real-world width, rather than a value tied exactly to some odd zoom."""
    max_len = width_ft * 0.35
    candidates = [c for c in SCALE_BAR_CANDIDATES_FT if c <= max_len]
    return candidates[-1] if candidates else SCALE_BAR_CANDIDATES_FT[0]
