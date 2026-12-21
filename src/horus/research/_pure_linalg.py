# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Pure-Python fallback array/linalg backend for offline CI without NumPy."""

from __future__ import annotations

import cmath
import math
from typing import Any, Sequence


def _prod(shape: tuple[int, ...]) -> int:
    out = 1
    for s in shape:
        out *= s
    return out


def _strides(shape: tuple[int, ...]) -> tuple[int, ...]:
    acc = 1
    rev: list[int] = []
    for s in reversed(shape):
        rev.append(acc)
        acc *= s
    return tuple(reversed(rev))


def _unravel(flat_idx: int, shape: tuple[int, ...]) -> tuple[int, ...]:
    coords: list[int] = []
    rem = flat_idx
    for s in reversed(shape):
        coords.append(rem % s)
        rem //= s
    return tuple(reversed(coords))


class _PureArray:
    """Minimal pure-Python complex/real ndarray covering HeavyHexMPS operations."""

    def __init__(self, shape: tuple[int, ...], data: list[Any]) -> None:
        self.shape = tuple(shape)
        self._data = list(data)

    def __len__(self) -> int:
        return self.shape[0] if self.shape else 0

    def reshape(self, *dims: Any) -> _PureArray:
        new_shape = tuple(dims[0]) if len(dims) == 1 and isinstance(dims[0], tuple) else tuple(dims)
        if _prod(new_shape) != len(self._data):
            raise ValueError(f"cannot reshape {self.shape} into {new_shape}")
        return _PureArray(new_shape, self._data)

    def conj(self) -> _PureArray:
        return _PureArray(
            self.shape,
            [x.conjugate() if isinstance(x, complex) else x for x in self._data],
        )

    @property
    def T(self) -> _PureArray:
        if len(self.shape) != 2:
            raise ValueError("T only supported for 2D arrays")
        rows, cols = self.shape
        out = [self._data[r * cols + c] for c in range(cols) for r in range(rows)]
        return _PureArray((cols, rows), out)

    def _expand_key(self, key: Any) -> tuple[Any, ...]:
        if not isinstance(key, tuple):
            key = (key,)
        if len(key) < len(self.shape) and not any(k is None for k in key):
            key = key + (slice(None),) * (len(self.shape) - len(key))
        return key

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, _PureArray) and key.shape == (self.shape[0],) and all(isinstance(v, bool) for v in key._data):
            row_stride = _prod(self.shape[1:])
            sel: list[Any] = []
            for r, flag in enumerate(key._data):
                if flag:
                    sel.extend(self._data[r * row_stride : (r + 1) * row_stride])
            return _PureArray((sum(1 for f in key._data if f),) + self.shape[1:], sel)
        key = self._expand_key(key)
        # Support None (newaxis) insertion
        if any(k is None for k in key):
            base_key = tuple(k for k in key if k is not None)
            sub = self[base_key] if base_key else self
            if not isinstance(sub, _PureArray):
                sub = _PureArray((), [sub])
            new_shape: list[int] = []
            it = iter(sub.shape)
            for k in key:
                if k is None:
                    new_shape.append(1)
                elif isinstance(k, slice):
                    new_shape.append(next(it))
            return _PureArray(tuple(new_shape), sub._data)

        axes_indices: list[list[int]] = []
        out_shape: list[int] = []
        for dim_size, k in zip(self.shape, key):
            if isinstance(k, int):
                idx = k if k >= 0 else dim_size + k
                axes_indices.append([idx])
            elif isinstance(k, slice):
                rng = list(range(*k.indices(dim_size)))
                axes_indices.append(rng)
                out_shape.append(len(rng))
            else:
                raise TypeError(f"Unsupported index {k!r}")
        st = _strides(self.shape)
        out: list[Any] = []

        def rec(depth: int, offset: int) -> None:
            if depth == len(axes_indices):
                out.append(self._data[offset])
                return
            stride = st[depth]
            for idx in axes_indices[depth]:
                rec(depth + 1, offset + idx * stride)

        rec(0, 0)
        if not out_shape:
            return out[0]
        return _PureArray(tuple(out_shape), out)

    def __setitem__(self, key: Any, value: Any) -> None:
        if isinstance(key, _PureArray) and key.shape == (self.shape[0],) and all(isinstance(v, bool) for v in key._data):
            row_stride = _prod(self.shape[1:])
            vdata = value._data if isinstance(value, _PureArray) else [value] * row_stride
            vi = 0
            for r, flag in enumerate(key._data):
                if flag:
                    for c in range(row_stride):
                        self._data[r * row_stride + c] = vdata[vi]
                        vi += 1
            return
        key = self._expand_key(key)
        axes_indices: list[list[int]] = []
        sub_shape: list[int] = []
        for dim_size, k in zip(self.shape, key):
            if isinstance(k, int):
                idx = k if k >= 0 else dim_size + k
                axes_indices.append([idx])
            elif isinstance(k, slice):
                rng = list(range(*k.indices(dim_size)))
                axes_indices.append(rng)
                sub_shape.append(len(rng))
            else:
                raise TypeError(f"Unsupported index {k!r}")
        st = _strides(self.shape)
        vdata = value._data if isinstance(value, _PureArray) else None
        idx_box = [0]

        def rec(depth: int, offset: int) -> None:
            if depth == len(axes_indices):
                if vdata is not None:
                    self._data[offset] = vdata[idx_box[0]]
                    idx_box[0] += 1
                else:
                    self._data[offset] = value
                return
            stride = st[depth]
            for idx in axes_indices[depth]:
                rec(depth + 1, offset + idx * stride)

        rec(0, 0)

    def _binop(self, other: Any, fn: Any) -> _PureArray:
        if not isinstance(other, _PureArray):
            return _PureArray(self.shape, [fn(a, other) for a in self._data])
        if self.shape == other.shape:
            return _PureArray(self.shape, [fn(a, b) for a, b in zip(self._data, other._data)])
        # 2D broadcasting (e.g. (k, 1) * (k, n) or (m, k) * (1, k))
        ndim = max(len(self.shape), len(other.shape))
        s1 = (1,) * (ndim - len(self.shape)) + self.shape
        s2 = (1,) * (ndim - len(other.shape)) + other.shape
        out_shape = tuple(max(a, b) for a, b in zip(s1, s2))
        st1 = _strides(s1)
        st2 = _strides(s2)
        out: list[Any] = []
        for flat in range(_prod(out_shape)):
            coords = _unravel(flat, out_shape)
            o1 = sum((0 if s1[d] == 1 else coords[d]) * st1[d] for d in range(ndim))
            o2 = sum((0 if s2[d] == 1 else coords[d]) * st2[d] for d in range(ndim))
            out.append(fn(self._data[o1], other._data[o2]))
        return _PureArray(out_shape, out)

    def __mul__(self, other: Any) -> _PureArray:
        return self._binop(other, lambda a, b: a * b)

    def __rmul__(self, other: Any) -> _PureArray:
        return self._binop(other, lambda a, b: b * a)

    def __truediv__(self, other: Any) -> _PureArray:
        return self._binop(other, lambda a, b: a / b)

    def __pow__(self, other: Any) -> _PureArray:
        return self._binop(other, lambda a, b: a**b)

    def __neg__(self) -> _PureArray:
        return _PureArray(self.shape, [-x for x in self._data])

    def __eq__(self, other: Any) -> _PureArray:  # type: ignore[override]
        return self._binop(other, lambda a, b: a == b)

    def __gt__(self, other: Any) -> _PureArray:
        return self._binop(other, lambda a, b: a > b)

    def __invert__(self) -> _PureArray:
        return _PureArray(self.shape, [not x for x in self._data])

    def __matmul__(self, other: _PureArray) -> _PureArray:
        if len(self.shape) != 2 or len(other.shape) != 2 or self.shape[1] != other.shape[0]:
            raise ValueError(f"matmul shape mismatch: {self.shape} @ {other.shape}")
        m, k = self.shape
        _, n = other.shape
        out = [0j] * (m * n)
        for i in range(m):
            for p in range(k):
                a_ip = self._data[i * k + p]
                if a_ip == 0:
                    continue
                for j in range(n):
                    out[i * n + j] += a_ip * other._data[p * n + j]
        return _PureArray((m, n), out)

    def __iter__(self) -> Any:
        if len(self.shape) == 1:
            return iter(self._data)
        return (self[i] for i in range(self.shape[0]))


def _flatten_nested(seq: Any) -> tuple[tuple[int, ...], list[complex]]:
    if not isinstance(seq, Sequence) or isinstance(seq, (str, bytes)):
        return (), [complex(seq)]
    if not seq:
        return (0,), []
    sub = [_flatten_nested(x) for x in seq]
    sub_shape = sub[0][0]
    flat: list[complex] = []
    for sh, d in sub:
        if sh != sub_shape:
            raise ValueError("inhomogeneous nested sequence")
        flat.extend(d)
    return (len(seq),) + sub_shape, flat


class _PureLinalg:
    @staticmethod
    def qr(mat: _PureArray, mode: str = "reduced") -> tuple[_PureArray, _PureArray]:
        m, n = mat.shape
        k = min(m, n)
        cols: list[list[complex]] = [[complex(mat._data[r * n + c]) for r in range(m)] for c in range(n)]
        q_cols: list[list[complex]] = []
        r_mat = [[0j for _ in range(n)] for _ in range(k)]
        for j in range(k):
            v = list(cols[j])
            for i in range(j):
                qi = q_cols[i]
                dot = sum(qi[r].conjugate() * v[r] for r in range(m))
                r_mat[i][j] = dot
                for r in range(m):
                    v[r] -= dot * qi[r]
            norm = math.sqrt(sum((x.real * x.real + x.imag * x.imag) for x in v))
            if norm < 1e-14:
                # Pick deterministic orthogonal unit vector when rank-deficient
                best = [0j] * m
                for cand in range(m):
                    e = [0j] * m
                    e[cand] = 1.0 + 0j
                    for i in range(j):
                        qi = q_cols[i]
                        dot = qi[cand].conjugate()
                        for r in range(m):
                            e[r] -= dot * qi[r]
                    en = math.sqrt(sum((x.real * x.real + x.imag * x.imag) for x in e))
                    if en > 1e-12:
                        best = [x / en for x in e]
                        break
                q_cols.append(best)
                r_mat[j][j] = 0j
            else:
                q_cols.append([x / norm for x in v])
                r_mat[j][j] = complex(norm)
        for j in range(k, n):
            v = cols[j]
            for i in range(k):
                qi = q_cols[i]
                r_mat[i][j] = sum(qi[r].conjugate() * v[r] for r in range(m))
        q_data = [q_cols[c][r] for r in range(m) for c in range(k)]
        r_data = [r_mat[r][c] for r in range(k) for c in range(n)]
        return _PureArray((m, k), q_data), _PureArray((k, n), r_data)

    @staticmethod
    def svd(mat: _PureArray, full_matrices: bool = False) -> tuple[_PureArray, _PureArray, _PureArray]:
        # One-sided complex Jacobi SVD on whichever orientation has fewer columns.
        m, n = mat.shape
        transposed = m < n
        if transposed:
            work = mat.conj().T
            m, n = n, m
        else:
            work = mat
        cols: list[list[complex]] = [[complex(work._data[r * n + c]) for r in range(m)] for c in range(n)]
        v_cols: list[list[complex]] = [[1.0 + 0j if r == c else 0j for r in range(n)] for c in range(n)]

        for _sweep in range(60):
            converged = True
            for p in range(n):
                for q in range(p + 1, n):
                    ap = cols[p]
                    aq = cols[q]
                    app = sum(x.real * x.real + x.imag * x.imag for x in ap)
                    aqq = sum(x.real * x.real + x.imag * x.imag for x in aq)
                    apq = sum(ap[r].conjugate() * aq[r] for r in range(m))
                    mag = abs(apq)
                    if mag <= 1e-14 * math.sqrt(max(app * aqq, 1e-300)):
                        continue
                    converged = False
                    phase = apq / mag
                    # Eliminate phase via apq_real = Re(phase.conj() * apq) = mag
                    tau = (aqq - app) / (2.0 * mag)
                    t = (1.0 / (tau + math.sqrt(1.0 + tau * tau))) if tau >= 0 else (-1.0 / (-tau + math.sqrt(1.0 + tau * tau)))
                    c = 1.0 / math.sqrt(1.0 + t * t)
                    s = t * c
                    # Rotate columns p and q: new_p = c*ap - s*phase.conj()*aq; new_q = s*phase*ap + c*aq
                    sp = s * phase
                    spc = s * phase.conjugate()
                    for r in range(m):
                        xp, xq = ap[r], aq[r]
                        ap[r] = c * xp - spc * xq
                        aq[r] = sp * xp + c * xq
                    vp, vq = v_cols[p], v_cols[q]
                    for r in range(n):
                        xp, xq = vp[r], vq[r]
                        vp[r] = c * xp - spc * xq
                        vq[r] = sp * xp + c * xq
            if converged:
                break

        norms = [math.sqrt(sum(x.real * x.real + x.imag * x.imag for x in cols[j])) for j in range(n)]
        order = sorted(range(n), key=lambda j: norms[j], reverse=True)
        k = min(m, n)
        s_vals = [norms[j] for j in order[:k]]
        u_cols: list[list[complex]] = []
        vh_rows: list[list[complex]] = []
        for idx, j in enumerate(order[:k]):
            sigma = norms[j]
            if sigma > 1e-14:
                u_cols.append([x / sigma for x in cols[j]])
            else:
                u_cols.append([1.0 + 0j if r == idx else 0j for r in range(m)])
            vh_rows.append([v_cols[j][r].conjugate() for r in range(n)])
        u_arr = _PureArray((m, k), [u_cols[c][r] for r in range(m) for c in range(k)])
        s_arr = _PureArray((k,), s_vals)
        vh_arr = _PureArray((k, n), [x for row in vh_rows for x in row])
        if transposed:
            return vh_arr.conj().T, s_arr, u_arr.conj().T
        return u_arr, s_arr, vh_arr


class PureNumPy:
    complex128 = complex
    uint8 = int
    linalg = _PureLinalg()

    @staticmethod
    def exp(x: complex | float) -> complex:
        return cmath.exp(x)

    @staticmethod
    def array(obj: Any, dtype: Any = None) -> _PureArray:
        shape, data = _flatten_nested(obj)
        return _PureArray(shape, data)

    @staticmethod
    def zeros(shape: tuple[int, ...], dtype: Any = None) -> _PureArray:
        return _PureArray(shape, [0j] * _prod(shape))

    @staticmethod
    def ones(shape: tuple[int, ...], dtype: Any = None) -> _PureArray:
        return _PureArray(shape, [1.0 + 0j] * _prod(shape))

    @staticmethod
    def empty(shape: tuple[int, ...], dtype: Any = None) -> _PureArray:
        return _PureArray(shape, [0j] * _prod(shape))

    @staticmethod
    def frombuffer(buf: bytes, dtype: Any = None) -> _PureArray:
        return _PureArray((len(buf),), list(buf))

    @staticmethod
    def any(arr: _PureArray) -> bool:
        return any(bool(x) for x in arr._data)

    @staticmethod
    def count_nonzero(arr: _PureArray) -> int:
        return sum(1 for x in arr._data if bool(x))

    @staticmethod
    def sum(arr: _PureArray) -> Any:
        return sum(arr._data)

    @staticmethod
    def real(arr: _PureArray) -> _PureArray:
        return _PureArray(arr.shape, [x.real if isinstance(x, complex) else float(x) for x in arr._data])

    @staticmethod
    def tensordot(a: _PureArray, b: _PureArray, axes: tuple[list[int], list[int]]) -> _PureArray:
        (ax_a,), (ax_b,) = axes
        ax_a = ax_a if ax_a >= 0 else len(a.shape) + ax_a
        ax_b = ax_b if ax_b >= 0 else len(b.shape) + ax_b
        contract = a.shape[ax_a]
        if contract != b.shape[ax_b]:
            raise ValueError("tensordot dimension mismatch")
        rem_a = [a.shape[i] for i in range(len(a.shape)) if i != ax_a]
        rem_b = [b.shape[i] for i in range(len(b.shape)) if i != ax_b]
        out_shape = tuple(rem_a + rem_b)
        st_a = _strides(a.shape)
        st_b = _strides(b.shape)
        out: list[complex] = []
        for flat_a in range(_prod(tuple(rem_a)) if rem_a else 1):
            ca = list(_unravel(flat_a, tuple(rem_a))) if rem_a else []
            ca.insert(ax_a, 0)
            for flat_b in range(_prod(tuple(rem_b)) if rem_b else 1):
                cb = list(_unravel(flat_b, tuple(rem_b))) if rem_b else []
                cb.insert(ax_b, 0)
                acc = 0j
                base_a = sum(ca[d] * st_a[d] for d in range(len(a.shape)))
                base_b = sum(cb[d] * st_b[d] for d in range(len(b.shape)))
                for k in range(contract):
                    acc += a._data[base_a + k * st_a[ax_a]] * b._data[base_b + k * st_b[ax_b]]
                out.append(acc)
        return _PureArray(out_shape, out)

    @staticmethod
    def einsum(subscripts: str, a: _PureArray, b: _PureArray) -> _PureArray:
        if subscripts != "ab,lbr->lar":
            raise ValueError(f"Unsupported pure einsum: {subscripts}")
        l_dim, _, r_dim = b.shape
        out = [0j] * (l_dim * 2 * r_dim)
        for l_idx in range(l_dim):
            for a_idx in range(2):
                for r_idx in range(r_dim):
                    out[(l_idx * 2 + a_idx) * r_dim + r_idx] = (
                        a._data[a_idx * 2 + 0] * b._data[(l_idx * 2 + 0) * r_dim + r_idx]
                        + a._data[a_idx * 2 + 1] * b._data[(l_idx * 2 + 1) * r_dim + r_idx]
                    )
        return _PureArray((l_dim, 2, r_dim), out)
