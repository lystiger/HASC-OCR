"""Row rules (spec criteria 25-27). A rule never changes a number; None means skipped.

There is no net-weight arithmetic rule (decision 014, bot-replies R12): Cả bì - Lõi - Bìa rarely equals Sau trừ bì
exactly, so a small mismatch is normal. Flags already stored on old sheets stay as history."""

TOLERANCE = 0.05


def _number(row, field):
    value = row["cells"].get(field, {}).get("value")
    return value if isinstance(value, float | int) else None


def thickness_rule(row):
    """The average of the six thicknesses = the written average."""
    values = [_number(row, f"thickness_{i}") for i in range(1, 7)]
    average = _number(row, "thickness_avg")
    if None in values or average is None:
        return None
    return abs(sum(values) / 6 - average) <= TOLERANCE


def failures(row, layout="form_a"):
    """List rule failure names ('thickness') for a row."""
    found = []
    if thickness_rule(row) is False:
        found.append("thickness")
    return found


_failures = failures


def flag_row(row, layout="form_a"):
    """Return all flags for a row: rule failures plus doubtful cells."""
    return failures(row, layout) + [
        f"doubt:{field}" for field, cell in row.get("cells", {}).items() if cell.get("doubt")
    ]
