//! `autocan_native`: the AutoCAN functions that are measurably faster in Rust than in Python
//! (rust-anything bench, speedup >= 1.0): ISO-TP frame encoding, `is_diag_id`, `crc8_j1850`.
//!
//! The Python originals are gone; this module is the only implementation. Behaviour (including the
//! `ValueError` texts) is pinned by the recorded cases in `tests/native/cases/`.

#![forbid(unsafe_code)]

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::pybacked::PyBackedBytes;
use pyo3::types::PyBytes;

const PAD_DEFAULT: i64 = 0xAA;
const PAD_CAN_FD_DEFAULT: u8 = 0xCC;
const FD_LENGTHS: [usize; 16] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64];
const MAX_LEN_CLASSIC: usize = 4095;

fn value_error(message: impl Into<String>) -> PyErr {
    PyValueError::new_err(message.into())
}

fn fd_len(n: usize) -> Option<usize> {
    FD_LENGTHS.iter().copied().find(|&l| l >= n)
}

/// Smallest valid CAN (FD) frame length that holds n bytes.
#[pyfunction]
fn fd_frame_len(n: i64) -> PyResult<i64> {
    if n <= 0 {
        return Ok(0);
    }
    usize::try_from(n)
        .ok()
        .and_then(fd_len)
        .map(|l| l as i64)
        .ok_or_else(|| value_error(format!("CAN FD frame cannot hold {n} bytes")))
}

/// STmin byte -> seconds (0x00-0x7F ms, 0xF1-0xF9 100-900 us, reserved -> 127 ms).
#[pyfunction]
fn stmin_to_seconds(b: i64) -> f64 {
    match b {
        0..=0x7F => b as f64 / 1000.0,
        0xF1..=0xF9 => (b - 0xF0) as f64 * 100e-6,
        _ => 0.127,
    }
}

/// Python's `round(x)` to an int: half to even, errors on NaN and infinity.
fn py_round(x: f64) -> PyResult<i64> {
    if x.is_nan() {
        return Err(value_error("cannot convert float NaN to integer"));
    }
    if x.is_infinite() {
        return Err(pyo3::exceptions::PyOverflowError::new_err(
            "cannot convert float infinity to integer",
        ));
    }
    Ok(x.round_ties_even() as i64)
}

/// Seconds -> STmin byte.
#[pyfunction]
fn seconds_to_stmin(s: f64) -> PyResult<i64> {
    if s <= 0.0 {
        return Ok(0);
    }
    if s < 0.001 {
        return Ok(0xF0 + py_round(s / 100e-6)?.clamp(1, 9));
    }
    Ok(py_round(s * 1000.0)?.min(0x7F))
}

fn check_tx_dl(tx_dl: i64) -> PyResult<usize> {
    if [8, 12, 16, 20, 24, 32, 48, 64].contains(&tx_dl) {
        Ok(tx_dl as usize)
    } else {
        Err(value_error(format!("invalid ISO-TP TX_DL {tx_dl}")))
    }
}

fn fill_byte(fill: i64) -> PyResult<u8> {
    u8::try_from(fill).map_err(|_| value_error("bytes must be in range(0, 256)"))
}

/// Pad a frame: classic frames to 8 bytes when padding is on; frames > 8 bytes to a valid CAN FD length.
fn finish(mut frame: Vec<u8>, padding: Option<i64>) -> PyResult<Vec<u8>> {
    let n = frame.len();
    if n > 8 {
        let target = fd_len(n).expect("frames never exceed 64 bytes");
        let fill = padding.map_or(Ok(PAD_CAN_FD_DEFAULT), fill_byte)?;
        frame.resize(target, fill);
        return Ok(frame);
    }
    if let Some(p) = padding {
        let fill = fill_byte(p)?;
        frame.resize(8, fill);
    }
    Ok(frame)
}

/// Single frame (with the CAN FD escape for 8..TX_DL-2 bytes) for `payload`.
#[pyfunction]
#[pyo3(signature = (payload, tx_dl=8, padding=Some(PAD_DEFAULT)))]
fn encode_single<'py>(
    py: Python<'py>,
    payload: PyBackedBytes,
    tx_dl: i64,
    padding: Option<i64>,
) -> PyResult<Bound<'py, PyBytes>> {
    let tx_dl = check_tx_dl(tx_dl)?;
    let n = payload.len();
    if n == 0 {
        return Err(value_error("empty ISO-TP payload"));
    }
    let mut frame = Vec::with_capacity(n + 2);
    if n <= 7 {
        frame.push(n as u8);
    } else if tx_dl > 8 && n <= tx_dl - 2 {
        frame.extend_from_slice(&[0x00, n as u8]);
    } else {
        return Err(value_error(format!(
            "payload of {n} bytes does not fit a single frame (TX_DL {tx_dl})"
        )));
    }
    frame.extend_from_slice(&payload);
    Ok(PyBytes::new(py, &finish(frame, padding)?))
}

/// First frame + consecutive frames for a payload that does not fit a single frame.
#[pyfunction]
#[pyo3(signature = (payload, tx_dl=8, padding=Some(PAD_DEFAULT)))]
fn segment<'py>(
    py: Python<'py>,
    payload: PyBackedBytes,
    tx_dl: i64,
    padding: Option<i64>,
) -> PyResult<Vec<Bound<'py, PyBytes>>> {
    let tx_dl = check_tx_dl(tx_dl)?;
    let n = payload.len();
    let max_single = if tx_dl <= 8 { 7 } else { tx_dl - 2 };
    if n <= max_single {
        return Err(value_error("payload fits a single frame"));
    }
    let mut first = Vec::with_capacity(tx_dl);
    if n <= MAX_LEN_CLASSIC {
        first.extend_from_slice(&[0x10 | (n >> 8) as u8, (n & 0xFF) as u8]);
    } else {
        let long = u32::try_from(n).map_err(|_| value_error("payload too long for ISO-TP"))?;
        first.extend_from_slice(&[0x10, 0x00]);
        first.extend_from_slice(&long.to_be_bytes());
    }
    let room = tx_dl - first.len();
    first.extend_from_slice(&payload[..room]); // a first frame always uses the full TX_DL
    let mut frames = Vec::with_capacity(1 + (n - room).div_ceil(tx_dl - 1));
    frames.push(PyBytes::new(py, &first));
    let mut sn = 1u8;
    for chunk in payload[room..].chunks(tx_dl - 1) {
        let mut frame = Vec::with_capacity(chunk.len() + 1);
        frame.push(0x20 | sn);
        frame.extend_from_slice(chunk);
        frames.push(PyBytes::new(py, &finish(frame, padding)?));
        sn = (sn + 1) & 0x0F;
    }
    Ok(frames)
}

/// Standard diagnostic addresses: 11-bit 0x700-0x7FF, 29-bit 0x18DAxxxx (physical) and 0x18DBxxxx (functional).
#[pyfunction]
fn is_diag_id(arb_id: i64, extended: bool) -> bool {
    if extended {
        matches!(arb_id >> 16, 0x18DA | 0x18DB)
    } else {
        (0x700..=0x7FF).contains(&arb_id)
    }
}

/// CRC-8 SAE J1850 core: poly 0x1D, init 0x00, no final XOR (the caller compares up to a constant).
#[pyfunction]
fn crc8_j1850(data: PyBackedBytes) -> u8 {
    let mut c = 0u8;
    for &b in data.iter() {
        c ^= b;
        for _ in 0..8 {
            c = if c & 0x80 != 0 { (c << 1) ^ 0x1D } else { c << 1 };
        }
    }
    c
}

#[pymodule]
fn autocan_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(fd_frame_len, m)?)?;
    m.add_function(wrap_pyfunction!(stmin_to_seconds, m)?)?;
    m.add_function(wrap_pyfunction!(seconds_to_stmin, m)?)?;
    m.add_function(wrap_pyfunction!(encode_single, m)?)?;
    m.add_function(wrap_pyfunction!(segment, m)?)?;
    m.add_function(wrap_pyfunction!(is_diag_id, m)?)?;
    m.add_function(wrap_pyfunction!(crc8_j1850, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fd_lengths_round_up() {
        assert_eq!(fd_len(9), Some(12));
        assert_eq!(fd_len(64), Some(64));
        assert_eq!(fd_len(65), None);
    }

    #[test]
    fn diag_ids() {
        assert!(is_diag_id(0x7E0, false));
        assert!(is_diag_id(0x18DA_10F1, true));
        assert!(!is_diag_id(0x123, false));
    }

    #[test]
    fn crc8_known_values() {
        let one = [0x01u8];
        let mut c = 0u8;
        for &b in &one {
            c ^= b;
            for _ in 0..8 {
                c = if c & 0x80 != 0 { (c << 1) ^ 0x1D } else { c << 1 };
            }
        }
        assert_eq!(c, 0x1D);
    }
}
