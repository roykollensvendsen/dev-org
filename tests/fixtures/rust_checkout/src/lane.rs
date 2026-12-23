//! One lane and how many cars stand in it.

pub struct Lane {
    pub cars: u32,
    pub closed: bool,
}

impl Lane {
    /// Whether cars may enter the lane.
    pub fn is_open(&self) -> bool {
        !self.closed
    }
}
