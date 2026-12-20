//! Decide when to move to the second tech level, from the time played and the
//! military pressure received (see [`crate::pressure`]).
//!
//! A score of zero or more means go. With the default weights that is 8 minutes
//! in a quiet game, rising to 16 under the heaviest pressure, which leaves time
//! to have the T2 plant standing by minute 20.

use crate::perceptron::{Perceptron, PerceptronTrace};
use serde_json::Value;

pub const WEIGHTS_FILE: &str = "tech-weights.json";
const EMBEDDED_WEIGHTS: &str = include_str!("../package/tech-weights.json");
/// The `game_time` input is one at 20 minutes.
const TIME_SCALE_FRAMES: f32 = 20.0 * 60.0 * 30.0;

/// The JSON weights use this order.
pub const FEATURES: [&str; 2] = ["game_time", "military_pressure"];

pub fn inputs(frame: i32, pressure: f32) -> [f32; FEATURES.len()] {
    [frame as f32 / TIME_SCALE_FRAMES, pressure]
}

pub struct TechModel(Perceptron<{ FEATURES.len() }>);

impl TechModel {
    pub fn parse(json: &str) -> Result<Self, String> {
        Perceptron::parse(json).map(Self)
    }

    pub fn embedded() -> Self {
        Self::parse(EMBEDDED_WEIGHTS).expect("embedded tech weights must be valid")
    }

    pub fn score(&self, inputs: [f32; FEATURES.len()]) -> f64 {
        self.0.score(inputs)
    }

    pub fn trace(&self, inputs: [f32; FEATURES.len()]) -> PerceptronTrace {
        self.0.trace(inputs)
    }

    pub fn to_json(&self) -> Value {
        serde_json::to_value(self.0.to_weights()).expect("validated tech weights serialize")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MINUTE: i32 = 60 * 30;

    fn goes(minutes: i32, pressure: f32) -> bool {
        // One second past the minute, clear of rounding at the threshold.
        TechModel::embedded().score(inputs(minutes * MINUTE + 30, pressure)) >= 0.0
    }

    #[test]
    fn quiet_games_tech_at_eight_minutes_and_hard_pressed_ones_by_sixteen() {
        assert!(!goes(7, 0.0));
        assert!(goes(8, 0.0));
        assert!(!goes(11, 0.5));
        assert!(goes(12, 0.5));
        assert!(!goes(15, 1.0));
        assert!(goes(16, 1.0));
    }
}
