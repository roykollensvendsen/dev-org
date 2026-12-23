//! A small crate the quality tests measure: one module that uses another.

pub mod lane;

use crate::lane::Lane;

/// The cars of every open lane, added up.
pub fn open_cars(lanes: &[Lane]) -> u32 {
    let mut sum = 0;
    for lane in lanes {
        if lane.is_open() {
            sum += lane.cars;
        }
    }
    sum
}
