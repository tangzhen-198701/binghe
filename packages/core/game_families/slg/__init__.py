"""Pure count evidence for SLG inventory and capacity checks. No game policy."""

COUNT_ADVICE = (
    ("compare_counts", "数量需要两帧一致，读数不一致时重新核实。"),
    ("unknown_not_zero", "缺失或模糊的数量不能填零。"),
)


def quantity(value: object, *, ceiling: int | None = None) -> int | None:
    """Validate an observed whole count without coercing missing values to zero."""
    if type(value) is not int or value < 0:
        return None
    if ceiling is not None and (type(ceiling) is not int or value > ceiling):
        return None
    return value


def confirmed_quantity(first: object, second: object) -> int | None:
    """Require both observations to be valid, including the type of each operand."""
    value = quantity(first)
    return value if value is not None and quantity(second) == value else None
