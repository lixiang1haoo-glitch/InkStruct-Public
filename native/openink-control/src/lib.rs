mod device;
mod job_timing;
mod positioning;
mod model {
    use serde::{Deserialize, Serialize};
    #[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
    pub struct Point { pub x: f64, pub y: f64 }
    #[derive(Clone, Debug, Serialize, Deserialize)]
    pub struct Document {
        pub name: String,
        pub width_mm: f64,
        pub height_mm: f64,
        pub strokes: Vec<Vec<Point>>,
    }
}
