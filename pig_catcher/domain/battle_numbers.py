"""Battle v20 胜利权重整数结算；概率、粒子和伤势权重仍保留精确刻度。"""

from fractions import Fraction


def round_victory(value: int | Fraction, *, minimum: int | None = None) -> int:
    """以精确分数四舍五入，半整数远离零，避免浮点和银行家舍入。"""

    exact = Fraction(value)
    absolute = abs(exact)
    rounded = (2 * absolute.numerator + absolute.denominator) // (2 * absolute.denominator)
    result = -rounded if exact < 0 else rounded
    return max(minimum, result) if minimum is not None else result
