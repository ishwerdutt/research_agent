from collections.abc import Iterable
import math
from typing import Any


class NumericalCheckError(AssertionError):
    """Raised when a numerical shape, finiteness, or closeness assertion fails."""


def _to_nested_python(value: Any) -> Any:
    if hasattr(value, "tolist") and callable(value.tolist):
        return value.tolist()
    if isinstance(value, tuple):
        return [_to_nested_python(item) for item in value]
    if isinstance(value, list):
        return [_to_nested_python(item) for item in value]
    return value


def infer_shape(value: Any) -> tuple[int, ...]:
    """Infer rectangular tensor shape from nested sequences or array-like objects."""
    if hasattr(value, "shape"):
        raw_shape = getattr(value, "shape")
        return tuple(int(dim) for dim in raw_shape)

    nested = _to_nested_python(value)
    if not isinstance(nested, list):
        return ()
    if not nested:
        return (0,)

    sub_shapes = [infer_shape(item) for item in nested]
    first_shape = sub_shapes[0]
    for idx, shape in enumerate(sub_shapes[1:], start=1):
        if shape != first_shape:
            raise NumericalCheckError(
                f"Ragged sequence at index {idx}: expected sub-shape {first_shape}, got {shape}."
            )
    return (len(nested), *first_shape)


def _iter_indexed_scalars(value: Any, prefix: tuple[int, ...] = ()) -> Iterable[tuple[tuple[int, ...], float]]:
    if isinstance(value, list):
        for idx, item in enumerate(value):
            yield from _iter_indexed_scalars(item, (*prefix, idx))
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise NumericalCheckError(
            f"Expected numeric scalar at index {prefix}, got {type(value).__name__}."
        )
    yield prefix, float(value)


def assert_shape(
    value: Any,
    expected_shape: tuple[int | None, ...],
    *,
    name: str = "tensor",
) -> tuple[int, ...]:
    """Assert that value matches expected_shape (None matches any dimension size)."""
    actual_shape = infer_shape(value)
    if len(actual_shape) != len(expected_shape):
        raise NumericalCheckError(
            f"{name} rank mismatch: expected {len(expected_shape)}D shape {expected_shape}, "
            f"got {len(actual_shape)}D shape {actual_shape}."
        )
    for axis, (actual_dim, expected_dim) in enumerate(zip(actual_shape, expected_shape)):
        if expected_dim is not None and actual_dim != expected_dim:
            raise NumericalCheckError(
                f"{name} dimension {axis} mismatch: expected {expected_dim}, "
                f"got {actual_dim} (actual shape {actual_shape})."
            )
    return actual_shape


def assert_finite(value: Any, *, name: str = "tensor") -> None:
    """Assert that every scalar element in value is finite (not NaN or Inf)."""
    nested = _to_nested_python(value)
    for idx, num in _iter_indexed_scalars(nested):
        if not math.isfinite(num):
            raise NumericalCheckError(
                f"{name} contains non-finite value {num!r} at index {idx}."
            )


def assert_allclose(
    actual: Any,
    expected: Any,
    *,
    rtol: float = 1e-5,
    atol: float = 1e-8,
    name: str = "tensor",
) -> None:
    """Assert matching shapes, finiteness, and elementwise closeness within rtol/atol."""
    actual_shape = infer_shape(actual)
    expected_shape = infer_shape(expected)
    if actual_shape != expected_shape:
        raise NumericalCheckError(
            f"{name} shape mismatch: actual {actual_shape} != expected {expected_shape}."
        )

    actual_nested = _to_nested_python(actual)
    expected_nested = _to_nested_python(expected)
    assert_finite(actual_nested, name=f"{name}.actual")
    assert_finite(expected_nested, name=f"{name}.expected")

    max_abs_diff = 0.0
    first_mismatch: tuple[tuple[int, ...], float, float] | None = None

    for (idx, a_val), (_, e_val) in zip(
        _iter_indexed_scalars(actual_nested),
        _iter_indexed_scalars(expected_nested),
    ):
        diff = abs(a_val - e_val)
        tol = atol + rtol * abs(e_val)
        if diff > max_abs_diff:
            max_abs_diff = diff
        if diff > tol and first_mismatch is None:
            first_mismatch = (idx, a_val, e_val)

    if first_mismatch is not None:
        idx, a_val, e_val = first_mismatch
        raise NumericalCheckError(
            f"{name} values not close (rtol={rtol}, atol={atol}): "
            f"first mismatch at {idx} ({a_val!r} vs {e_val!r}), max_abs_diff={max_abs_diff:.3e}."
        )


def render_numerical_test_helpers() -> str:
    """Return a self-contained helper snippet for generated sandbox pytest files."""
    return (
        "import math\n\n"
        "def assert_finite(values, name='tensor'):\n"
        "    if isinstance(values, (list, tuple)):\n"
        "        for item in values:\n"
        "            assert_finite(item, name=name)\n"
        "        return\n"
        "    assert math.isfinite(float(values)), f'{name} has non-finite value {values!r}'\n\n"
        "def assert_allclose(actual, expected, rtol=1e-5, atol=1e-8):\n"
        "    if isinstance(actual, (list, tuple)):\n"
        "        assert len(actual) == len(expected), f'length {len(actual)} != {len(expected)}'\n"
        "        for a, e in zip(actual, expected):\n"
        "            assert_allclose(a, e, rtol=rtol, atol=atol)\n"
        "        return\n"
        "    a, e = float(actual), float(expected)\n"
        "    assert math.isfinite(a) and math.isfinite(e)\n"
        "    assert abs(a - e) <= atol + rtol * abs(e), f'{a} != {e}'\n"
    )
