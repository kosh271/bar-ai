//! Profile weights for three independent defense decisions.

use crate::perceptron::{NetworkWeights, Perceptron, PerceptronTrace};
use serde::{Deserialize, Serialize};
#[cfg(test)]
use serde_json::Value;

pub const WEIGHTS_FILE: &str = "defense-weights.json";
const DEFAULT_WEIGHTS: &str = include_str!("../package/defense-weights.json");
const INPUTS: usize = 6;

/// Ordered feature names matching [`DefenseFeatures`] for telemetry and UI.
pub const DEFENSE_FEATURE_NAMES: [&str; INPUTS] = [
    "value", "exposure", "pressure", "coverage", "economy", "span",
];

/// Ordered feature names matching [`TemplateFeatures`] for telemetry and UI.
pub const TEMPLATE_FEATURE_NAMES: [&str; INPUTS] =
    ["ground", "air", "terrain", "economy", "coverage", "cost"];

/// Normalized facts about a friendly site. Value is the metal/economy worth
/// protecting, exposure is strategic risk, pressure is observed local danger,
/// coverage is existing defense saturation, economy is available capacity,
/// and span is the amount of ground to cover.
#[derive(Clone, Copy, Debug, Default, Serialize)]
pub struct DefenseFeatures {
    pub value: f32,
    pub exposure: f32,
    pub pressure: f32,
    pub coverage: f32,
    pub economy: f32,
    pub span: f32,
}

/// Normalized fit of one feasible template. Ground and air reflect threat
/// match, terrain and coverage reflect geometry, and economy and cost reflect
/// the site's budget and the amount of it the template actually consumes.
#[derive(Clone, Copy, Debug, Default, Serialize)]
pub struct TemplateFeatures {
    pub ground: f32,
    pub air: f32,
    pub terrain: f32,
    pub economy: f32,
    pub coverage: f32,
    pub cost: f32,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Weights {
    worth: NetworkWeights,
    spend: NetworkWeights,
    template: NetworkWeights,
    worth_threshold: f64,
    max_budget_metal: f32,
}

pub struct DefenseModels {
    worth: Perceptron<INPUTS>,
    spend: Perceptron<INPUTS>,
    template: Perceptron<INPUTS>,
    worth_threshold: f64,
    max_budget_metal: f32,
}

fn unit_inputs(values: [f32; INPUTS]) -> [f32; INPUTS] {
    values.map(|value| {
        if value.is_finite() {
            value.clamp(0.0, 1.0)
        } else {
            0.0
        }
    })
}

impl DefenseFeatures {
    fn inputs(self) -> [f32; INPUTS] {
        unit_inputs([
            self.value,
            self.exposure,
            self.pressure,
            self.coverage,
            self.economy,
            self.span,
        ])
    }
}

impl TemplateFeatures {
    fn inputs(self) -> [f32; INPUTS] {
        unit_inputs([
            self.ground,
            self.air,
            self.terrain,
            self.economy,
            self.coverage,
            self.cost,
        ])
    }
}

impl DefenseModels {
    pub fn parse(json: &str) -> Result<Self, String> {
        let weights: Weights = serde_json::from_str(json).map_err(|error| error.to_string())?;
        if !weights.worth_threshold.is_finite() {
            return Err("worth_threshold must be finite".into());
        }
        if !weights.max_budget_metal.is_finite() || weights.max_budget_metal <= 0.0 {
            return Err("max_budget_metal must be finite and positive".into());
        }
        let model = |name, value: NetworkWeights| {
            Perceptron::try_from(value).map_err(|error| format!("{name}: {error}"))
        };
        Ok(Self {
            worth: model("worth", weights.worth)?,
            spend: model("spend", weights.spend)?,
            template: model("template", weights.template)?,
            worth_threshold: weights.worth_threshold,
            max_budget_metal: weights.max_budget_metal,
        })
    }

    pub fn default_model() -> Self {
        Self::parse(DEFAULT_WEIGHTS).expect("embedded defense weights must be valid")
    }

    /// Return the score only for eligible sites, so filtering and sorting
    /// use exactly one evaluation per site.
    pub fn priority(&self, features: DefenseFeatures) -> Option<f64> {
        let score = self.worth.score(features.inputs());
        (score.is_finite() && score >= self.worth_threshold).then_some(score)
    }

    /// Convert the spend score to metal-equivalent units within the hard
    /// cap that the caller computes from the current economy.
    pub fn spend(&self, features: DefenseFeatures, metal_cap: f32) -> f32 {
        let score = self.spend.score(features.inputs());
        if score.is_finite() && metal_cap.is_finite() {
            (score.clamp(0.0, 1.0) as f32 * self.max_budget_metal).min(metal_cap.max(0.0))
        } else {
            0.0
        }
    }

    pub fn rank(&self, features: TemplateFeatures) -> f64 {
        let score = self.template.score(features.inputs());
        if score.is_finite() {
            score
        } else {
            f64::NEG_INFINITY
        }
    }

    pub fn worth_threshold(&self) -> f64 {
        self.worth_threshold
    }

    /// Serialize the active defense weights and thresholds for telemetry.
    pub fn to_json(&self) -> serde_json::Value {
        serde_json::to_value(Weights {
            worth: self.worth.to_weights(),
            spend: self.spend.to_weights(),
            template: self.template.to_weights(),
            worth_threshold: self.worth_threshold,
            max_budget_metal: self.max_budget_metal,
        })
        .unwrap_or(serde_json::Value::Null)
    }

    /// Evaluate site worth together with a full perceptron trace.
    pub fn trace_worth(&self, features: DefenseFeatures) -> (Option<f64>, PerceptronTrace) {
        let trace = self.worth.trace(features.inputs());
        let score =
            (trace.score.is_finite() && trace.score >= self.worth_threshold).then_some(trace.score);
        (score, trace)
    }

    /// Evaluate defense spending cap together with a full perceptron trace.
    pub fn trace_spend(&self, features: DefenseFeatures, metal_cap: f32) -> (f32, PerceptronTrace) {
        let trace = self.spend.trace(features.inputs());
        let cap = if trace.score.is_finite() && metal_cap.is_finite() {
            (trace.score.clamp(0.0, 1.0) as f32 * self.max_budget_metal).min(metal_cap.max(0.0))
        } else {
            0.0
        };
        (cap, trace)
    }

    /// Evaluate template ranking together with a full perceptron trace.
    pub fn trace_template(&self, features: TemplateFeatures) -> (f64, PerceptronTrace) {
        let trace = self.template.trace(features.inputs());
        let score = if trace.score.is_finite() {
            trace.score
        } else {
            f64::NEG_INFINITY
        };
        (score, trace)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defends_rich_exposed_sites_and_prioritizes_uncovered_economy() {
        let model = DefenseModels::default_model();
        let poor = DefenseFeatures {
            value: 0.12,
            exposure: 0.05,
            economy: 0.35,
            span: 0.20,
            ..DefenseFeatures::default()
        };
        let rich = DefenseFeatures {
            value: 0.85,
            ..poor
        };
        let threatened = DefenseFeatures {
            exposure: 0.8,
            pressure: 0.6,
            ..poor
        };
        let covered = DefenseFeatures {
            coverage: 1.0,
            ..rich
        };
        assert!(model.priority(poor).is_none());
        assert!(model.priority(rich).is_some());
        assert!(model.priority(threatened).is_some());
        assert!(model.priority(covered).is_none());
    }

    #[test]
    fn spend_increases_with_economy_and_threat_but_cannot_exceed_cap() {
        let model = DefenseModels::default_model();
        let basic = DefenseFeatures {
            value: 0.6,
            economy: 0.2,
            ..DefenseFeatures::default()
        };
        let rich = DefenseFeatures {
            economy: 0.8,
            pressure: 0.45,
            ..basic
        };
        let cheap = model.spend(basic, 2_000.0);
        assert!(cheap > 100.0);
        assert!(model.spend(rich, 2_000.0) > cheap);
        assert_eq!(model.spend(rich, 100.0), 100.0);
        assert_eq!(model.spend(rich, -1.0), 0.0);
        assert_eq!(model.spend(rich, f32::NAN), 0.0);
    }

    #[test]
    fn template_fit_can_outweigh_savings() {
        let model = DefenseModels::default_model();
        let bargain = TemplateFeatures {
            economy: 1.0,
            cost: 1.0,
            ..TemplateFeatures::default()
        };
        let fitted = TemplateFeatures {
            ground: 0.8,
            air: 0.8,
            terrain: 0.9,
            economy: 0.5,
            coverage: 0.8,
            cost: 0.5,
        };
        assert!(model.rank(fitted) > model.rank(bargain));
    }

    #[test]
    fn hidden_layers_work_and_wrong_input_dimensions_fail() {
        let mut weights: Value = serde_json::from_str(DEFAULT_WEIGHTS).unwrap();
        weights["worth"]["layers"] = serde_json::json!([
            {"weights": [[1, 0, 0, 0, 0, 0], [0, 1, 0, 0, 0, 0]],
             "bias": [-0.5, -0.5], "activation": "relu"},
            {"weights": [[1, 1]], "bias": [-0.1], "activation": "linear"}
        ]);
        let model = DefenseModels::parse(&weights.to_string()).unwrap();
        assert!(model.priority(DefenseFeatures::default()).is_none());
        assert!(
            model
                .priority(DefenseFeatures {
                    exposure: 0.7,
                    ..DefenseFeatures::default()
                })
                .is_some()
        );
        weights["worth"]["layers"][0]["weights"][0] = serde_json::json!([1, 0]);
        assert!(
            matches!(DefenseModels::parse(&weights.to_string()), Err(error) if error.starts_with("worth: layer 1"))
        );
    }
}
