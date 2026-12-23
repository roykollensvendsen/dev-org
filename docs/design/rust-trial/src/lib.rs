//! The small Rust crate the dev-org trial seeds and then extends.
//!
//! It deliberately carries one tiny, fixed helper so that the seeded issues
//! have a real base to build on and a test to sit next to.

/// Double an integer, the one helper the trial crate starts with.
pub fn double(value: i64) -> i64 {
    value * 2
}

#[cfg(test)]
mod tests {
    use super::double;

    #[test]
    fn double_zero_stays_zero() {
        assert_eq!(double(0), 0);
    }

    #[test]
    fn double_three_is_six() {
        assert_eq!(double(3), 6);
    }
}
