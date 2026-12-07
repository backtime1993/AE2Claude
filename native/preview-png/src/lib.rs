use std::borrow::Cow;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::PathBuf;

use pyo3::exceptions::PyValueError;
use pyo3::types::PyBytes;
use sha2::{Digest, Sha256};
use pyo3::prelude::*;

#[pyfunction]
#[pyo3(signature = (path, pixels, width, height, channels, icc_profile=None))]
fn encode(
    py: Python<'_>,
    path: PathBuf,
    pixels: &[u8],
    width: u32,
    height: u32,
    channels: u8,
    icc_profile: Option<&[u8]>,
) -> PyResult<()> {
    let color = match channels {
        3 => png::ColorType::Rgb,
        4 => png::ColorType::Rgba,
        _ => return Err(PyValueError::new_err("RGB or RGBA pixels required")),
    };
    let size = (width as usize)
        .checked_mul(height as usize)
        .and_then(|length| length.checked_mul(channels.into()));
    if width == 0 || height == 0 || size != Some(pixels.len()) {
        return Err(PyValueError::new_err(
            "Pixel buffer does not match image dimensions",
        ));
    }
    py.detach(|| -> std::io::Result<()> {
        let mut output = BufWriter::with_capacity(256 * 1024, File::create(path)?);
        let mut info = png::Info::with_size(width, height);
        info.color_type = color;
        info.bit_depth = png::BitDepth::Eight;
        info.icc_profile = icc_profile.map(Cow::Borrowed);
        let mut encoder = png::Encoder::with_info(&mut output, info)?;
        encoder.set_deflate_compression(png::DeflateCompression::Level(6));
        encoder.set_filter(png::Filter::Adaptive);
        let mut writer = encoder.write_header()?;
        writer.write_image_data(pixels)?;
        writer.finish()?;
        output.flush()
    })?;
    Ok(())
}

/// Compare visible RGB over black plus the alpha plane, using integer rounding
/// identical to Pillow's alpha composite. Return a one-byte heat map per pixel.
#[pyfunction]
fn pixel_diff<'py>(
    py: Python<'py>, a: &[u8], b: &[u8], width: usize, threshold: u8,
) -> PyResult<(Bound<'py, PyBytes>, u64, u64, u8, Option<[usize; 4]>)> {
    let stride = width.checked_mul(4).filter(|s| *s > 0)
        .ok_or_else(|| PyValueError::new_err("invalid width"))?;
    if a.len() != b.len() || a.is_empty() || a.len() % stride != 0 {
        return Err(PyValueError::new_err("RGBA dimensions do not match"));
    }
    let (heat, count, sum, max, bbox) = py.detach(|| {
        let mut heat = Vec::with_capacity(a.len() / 4);
        let (mut count, mut sum, mut max) = (0u64, 0u64, 0u8);
        let mut bbox = [width, a.len() / stride, 0, 0];
        for (i, (p, q)) in a.chunks_exact(4).zip(b.chunks_exact(4)).enumerate() {
            let mut delta = p[3].abs_diff(q[3]);
            sum += u64::from(delta);
            for c in 0..3 {
                let over_black = |v: &[u8]| ((u16::from(v[c]) * u16::from(v[3]) + 127) / 255) as u8;
                let d = over_black(p).abs_diff(over_black(q));
                delta = delta.max(d);
                sum += u64::from(d);
            }
            max = max.max(delta);
            heat.push(delta);
            if delta > threshold {
                count += 1;
                let (x, y) = (i % width, i / width);
                bbox = [bbox[0].min(x), bbox[1].min(y), bbox[2].max(x+1), bbox[3].max(y+1)];
            }
        }
        (heat, count, sum, max, (count>0).then_some(bbox))
    });
    Ok((PyBytes::new(py, &heat), count, sum, max, bbox))
}

#[pyfunction]
fn digest_file(py: Python<'_>, path: PathBuf) -> PyResult<String> {
    Ok(py.detach(|| -> std::io::Result<String> {
        let mut input = File::open(path)?;
        let mut digest = Sha256::new();
        std::io::copy(&mut input, &mut digest)?;
        Ok(format!("{:x}", digest.finalize()))
    })?)
}

#[pymodule]
fn _preview_png(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(encode, module)?)?;
    module.add_function(wrap_pyfunction!(pixel_diff, module)?)?;
    module.add_function(wrap_pyfunction!(digest_file, module)?)?;
    Ok(())
}
