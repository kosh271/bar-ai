//! Decide when to start an air program beyond the initial factory line.

use crate::perceptron::{Perceptron, PerceptronTrace};

pub const WEIGHTS_FILE: &str = "air-weights.json";
const EMBEDDED_WEIGHTS: &str = include_str!("../package/air-weights.json");
const INPUT_COUNT: usize = 4;

/// Ordered feature names matching [`AirInputs::features`] for telemetry and UI.
pub const AIR_FEATURE_NAMES: [&str; INPUT_COUNT] = [
    "starting_t2_ready",
    "upgrade_fraction",
    "metal_surplus",
    "energy_surplus",
];

pub struct AirInputs {
    pub starting_t2_ready: bool,
    pub initial_deposit_count: usize,
    /// Number of distinct initial deposits with a completed friendly T2 extractor.
    pub completed_t2_mexes: usize,
    /// Metal and energy available above the reserves set aside by the caller.
    pub metal_surplus: f32,
    pub energy_surplus: f32,
}

impl AirInputs {
    fn upgrade_fraction(&self) -> f32 {
        if self.initial_deposit_count == 0 {
            return 1.0;
        }
        self.completed_t2_mexes.min(self.initial_deposit_count) as f32
            / self.initial_deposit_count as f32
    }

    fn features(&self) -> [f32; INPUT_COUNT] {
        let normalized_surplus = |value: f32, full: f32| {
            if value.is_nan() {
                0.0
            } else {
                (value / full).clamp(0.0, 1.0)
            }
        };
        [
            u8::from(self.starting_t2_ready) as f32,
            self.upgrade_fraction(),
            normalized_surplus(self.metal_surplus, 1_000.0),
            normalized_surplus(self.energy_surplus, 12_000.0),
        ]
    }
}

pub struct AirModel(Perceptron<INPUT_COUNT>);

impl AirModel {
    pub fn parse(json: &str) -> Result<Self, String> {
        Perceptron::parse(json).map(Self)
    }

    pub fn embedded() -> Self {
        Self::parse(EMBEDDED_WEIGHTS).expect("embedded air weights must be valid")
    }

    pub fn score(&self, input: &AirInputs) -> f64 {
        self.0.score(input.features())
    }

    /// Check the two required milestones, then evaluate the weights once.
    /// Return the accepted score so the caller can log the same decision.
    pub fn start_score(&self, input: &AirInputs) -> Option<f64> {
        if !input.starting_t2_ready || input.completed_t2_mexes < input.initial_deposit_count {
            return None;
        }
        let score = self.score(input);
        (score.is_finite() && score >= 0.0).then_some(score)
    }

    /// Serialize the active air model weights for telemetry.
    pub fn to_json(&self) -> serde_json::Value {
        serde_json::to_value(self.0.to_weights()).unwrap_or(serde_json::Value::Null)
    }

    /// Trace the air-program perceptron evaluation regardless of milestone gate.
    pub fn trace(&self, input: &AirInputs) -> PerceptronTrace {
        self.0.trace(input.features())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MATURE: AirInputs = AirInputs {
        starting_t2_ready: true,
        initial_deposit_count: 3,
        completed_t2_mexes: 3,
        metal_surplus: 0.0,
        energy_surplus: 0.0,
    };

    #[test]
    fn embedded_weights_start_air_once_both_milestones_are_met() {
        let model = AirModel::embedded();
        assert!(model.start_score(&MATURE).is_some());
        assert!(
            !model
                .start_score(&AirInputs {
                    starting_t2_ready: false,
                    ..MATURE
                })
                .is_some()
        );
        assert!(
            !model
                .start_score(&AirInputs {
                    completed_t2_mexes: 2,
                    ..MATURE
                })
                .is_some()
        );
        assert!(
            model
                .start_score(&AirInputs {
                    initial_deposit_count: 0,
                    completed_t2_mexes: 0,
                    ..MATURE
                })
                .is_some()
        );
    }

    #[test]
    fn custom_weights_can_wait_for_liquidity_but_cannot_skip_milestones() {
        let weights = r#"{"layers":[{"weights":[[0,0,1,1]],"bias":[-1.1],"activation":"linear"}]}"#;
        let model = AirModel::parse(weights).unwrap();
        let surplus = AirInputs {
            metal_surplus: 600.0,
            energy_surplus: 9_000.0,
            ..MATURE
        };
        assert!(!model.start_score(&MATURE).is_some());
        assert!(model.start_score(&surplus).is_some());
        let early = AirInputs {
            completed_t2_mexes: 2,
            ..surplus
        };
        assert!(model.score(&early) > 0.0);
        assert!(!model.start_score(&early).is_some());
    }
}
