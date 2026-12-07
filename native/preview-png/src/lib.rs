use std::borrow::Cow;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::PathBuf;

use pyo3::exceptions::PyValueError;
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

#[pymodule]
fn _preview_png(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(encode, module)?)?;
    Ok(())
}
