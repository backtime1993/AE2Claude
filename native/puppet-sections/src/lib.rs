use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// Return (center, left, right) indices into the row-major opaque pixel list.
#[pyfunction]
fn sections(
    py: Python<'_>,
    u: PyBuffer<f64>,
    v: PyBuffer<f64>,
    targets: Vec<f64>,
    band: f64,
) -> PyResult<Vec<(usize, usize, usize)>> {
    let invalid = || {
        PyValueError::new_err(
            "expected finite targets, a nonnegative band and matching contiguous projections",
        )
    };
    if u.dimensions() != 1 || v.dimensions() != 1 || !band.is_finite() || band < 0.0 {
        return Err(invalid());
    }
    let (u, v) = (
        u.as_slice(py).ok_or_else(invalid)?,
        v.as_slice(py).ok_or_else(invalid)?,
    );
    if u.is_empty() || u.len() != v.len() || targets.iter().any(|x| !x.is_finite()) {
        return Err(invalid());
    }
    let mut output = Vec::with_capacity(targets.len());
    let mut candidates = Vec::new();
    for target in targets {
        candidates.clear();
        candidates.extend((0..u.len()).filter(|&i| (u[i].get() - target).abs() <= band));
        if candidates.is_empty() {
            let nearest = u
                .iter()
                .map(|x| (x.get() - target).abs())
                .fold(f64::INFINITY, f64::min);
            candidates
                .extend((0..u.len()).filter(|&i| (u[i].get() - target).abs() <= nearest + 1e-9));
        }
        let &first = candidates.first().ok_or_else(invalid)?;
        let (mut left, mut right) = (first, first);
        for &i in candidates.iter().skip(1) {
            if v[i].get() < v[left].get() {
                left = i;
            }
            if v[i].get() > v[right].get() {
                right = i;
            }
        }
        let middle = (v[left].get() + v[right].get()) * 0.5;
        let mut best = f64::INFINITY;
        let mut center = first;
        for &i in &candidates {
            let (a, b) = (u[i].get() - target, v[i].get() - middle);
            let distance = a * a + b * b;
            // NumPy argmin/argmax choose the first pixel when coordinates tie.
            if distance < best {
                best = distance;
                center = i;
            }
        }
        output.push((center, left, right));
    }
    Ok(output)
}

#[pymodule]
fn _puppet_sections(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(sections, module)?)?;
    Ok(())
}
