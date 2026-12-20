//! Rank feasible squad missions with one comparable score.

use crate::perceptron::{Perceptron, PerceptronTrace};
use serde_json::Value;

pub const WEIGHTS_FILE: &str = "mission-weights.json";
const EMBEDDED_WEIGHTS: &str = include_str!("../package/mission-weights.json");

/// Each input is scaled to 0..1 by the planner. The JSON uses this order.
pub const FEATURES: [&str; 6] = [
    "mission_value",
    "combat_risk",
    "travel_time",
    "confidence",
    "existing_commitment",
    "continuity",
];

pub struct MissionModel(Perceptron<{ FEATURES.len() }>);

impl MissionModel {
    pub fn parse(json: &str) -> Result<Self, String> {
        Perceptron::parse(json).map(Self)
    }

    pub fn embedded() -> Self {
        Self::parse(EMBEDDED_WEIGHTS).expect("embedded mission weights must be valid")
    }

    pub fn score(&self, inputs: [f32; FEATURES.len()]) -> f64 {
        self.0.score(inputs)
    }

    pub fn trace(&self, inputs: [f32; FEATURES.len()]) -> PerceptronTrace {
        self.0.trace(inputs)
    }

    pub fn to_json(&self) -> Value {
        serde_json::to_value(self.0.to_weights()).expect("validated mission weights serialize")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_viable_raid_can_beat_screening_until_other_squads_are_committed() {
        let model = MissionModel::embedded();
        let mut raid = [0.75, 0.20, 0.12, 0.85, 0.05, 0.0];
        let screen = [0.42, 0.16, 0.05, 1.0, 0.0, 0.0];
        assert!(model.score(raid) > model.score(screen));
        raid[4] = 0.80;
        assert!(model.score(raid) < model.score(screen));
    }
}
