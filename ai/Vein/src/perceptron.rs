//! Shared evaluator for the editable factory, defense and air policies.
//!
//! The number in `Perceptron<6>` is the number of inputs. It is a Rust
//! const generic. The compiler checks the size of the caller's input array.
//! JSON is checked once when loaded, before the first game update.

use serde::{Deserialize, Serialize};

/// Raw JSON shape. Keep it separate from the validated network so that a
/// malformed row can never reach the scoring code. A compound profile can
/// report which submodel failed by adding its name to the conversion error.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct NetworkWeights {
    layers: Vec<Layer>,
}

/// One output neuron per row, with a matching bias and shared activation.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Layer {
    weights: Vec<Vec<f32>>,
    bias: Vec<f32>,
    activation: Activation,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum Activation {
    Linear,
    Relu,
}

/// Per-layer activation snapshot emitted by [`Perceptron::trace`].
#[derive(Clone, Debug, Serialize)]
pub struct LayerTrace {
    /// Neuron outputs after applying bias and activation.
    pub outputs: Vec<f64>,
    /// Activation function name (`"linear"` or `"relu"`).
    pub activation: &'static str,
}

/// Detailed forward-pass trace of a single [`Perceptron`] evaluation.
#[derive(Clone, Debug, Serialize)]
pub struct PerceptronTrace {
    /// Exact input vector passed to the network.
    pub inputs: Vec<f64>,
    /// Output activations for every layer in order.
    pub layers: Vec<LayerTrace>,
    /// Final scalar output score.
    pub score: f64,
    /// Present when the network is a single linear layer.
    pub linear_weights: Option<Vec<f64>>,
    /// Bias of the single linear layer when applicable.
    pub linear_bias: Option<f64>,
}

impl Layer {
    /// Accumulate in double precision to preserve close ranking decisions.
    fn neuron(&self, index: usize, inputs: &[f64]) -> f64 {
        let weighted = self.weights[index]
            .iter()
            .zip(inputs)
            .map(|(&weight, &input)| f64::from(weight) * input)
            .sum::<f64>();
        let value = f64::from(self.bias[index]) + weighted;
        match self.activation {
            Activation::Linear => value,
            Activation::Relu => value.max(0.0),
        }
    }
}

/// The last layer always has one neuron. Storing it separately means
/// single-layer inference needs no intermediate heap allocation.
pub struct Perceptron<const INPUTS: usize> {
    hidden: Vec<Layer>,
    output: Layer,
}

impl<const INPUTS: usize> TryFrom<NetworkWeights> for Perceptron<INPUTS> {
    type Error = String;

    /// Check every row against the width of the preceding layer. Reject
    /// non-finite numbers and empty layers even if the final width is valid.
    fn try_from(mut model: NetworkWeights) -> Result<Self, String> {
        let mut inputs = INPUTS;
        for (index, layer) in model.layers.iter().enumerate() {
            let outputs = layer.weights.len();
            if outputs == 0
                || outputs != layer.bias.len()
                || layer.weights.iter().any(|row| row.len() != inputs)
                || !layer
                    .weights
                    .iter()
                    .flatten()
                    .chain(&layer.bias)
                    .all(|x| x.is_finite())
            {
                return Err(format!(
                    "layer {} has invalid dimensions or coefficients",
                    index + 1
                ));
            }
            inputs = outputs;
        }
        let output = model
            .layers
            .pop()
            .ok_or("the network must have at least one layer")?;
        if inputs != 1 {
            return Err("the last layer must return one score per candidate".into());
        }
        Ok(Self {
            hidden: model.layers,
            output,
        })
    }
}

impl<const INPUTS: usize> Perceptron<INPUTS> {
    /// Deserialize and validate an independent single-score model.
    pub fn parse(json: &str) -> Result<Self, String> {
        let weights: NetworkWeights =
            serde_json::from_str(json).map_err(|error| error.to_string())?;
        weights.try_into()
    }

    /// Default models read directly from a stack array. Custom hidden layers
    /// keep only the previous activation vector while computing the next.
    pub fn score(&self, inputs: [f32; INPUTS]) -> f64 {
        let features = inputs.map(f64::from);
        let mut hidden: Option<Vec<f64>> = None;
        for layer in &self.hidden {
            let previous = hidden.as_deref().unwrap_or(&features);
            hidden = Some(
                (0..layer.bias.len())
                    .map(|i| layer.neuron(i, previous))
                    .collect(),
            );
        }
        self.output
            .neuron(0, hidden.as_deref().unwrap_or(&features))
    }

    /// Reconstruct the validated weight configuration for serialization.
    pub fn to_weights(&self) -> NetworkWeights {
        let mut layers = self.hidden.clone();
        layers.push(self.output.clone());
        NetworkWeights { layers }
    }

    /// Evaluate the network while recording every layer's outputs for telemetry.
    pub fn trace(&self, inputs: [f32; INPUTS]) -> PerceptronTrace {
        let features = inputs.map(f64::from);
        let mut layers = Vec::with_capacity(self.hidden.len() + 1);
        let mut prev: Vec<f64> = features.to_vec();
        for layer in &self.hidden {
            let outputs: Vec<f64> = (0..layer.bias.len())
                .map(|i| layer.neuron(i, &prev))
                .collect();
            layers.push(LayerTrace {
                outputs: outputs.clone(),
                activation: match layer.activation {
                    Activation::Linear => "linear",
                    Activation::Relu => "relu",
                },
            });
            prev = outputs;
        }
        let score = self.output.neuron(0, &prev);
        layers.push(LayerTrace {
            outputs: vec![score],
            activation: match self.output.activation {
                Activation::Linear => "linear",
                Activation::Relu => "relu",
            },
        });
        let is_single_linear =
            self.hidden.is_empty() && matches!(self.output.activation, Activation::Linear);
        PerceptronTrace {
            inputs: features.to_vec(),
            layers,
            score,
            linear_weights: is_single_linear.then(|| {
                self.output.weights[0]
                    .iter()
                    .map(|&w| f64::from(w))
                    .collect()
            }),
            linear_bias: is_single_linear.then(|| f64::from(self.output.bias[0])),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn direct_and_identity_hidden_paths_give_the_same_linear_score() {
        let direct = Perceptron::<2>::parse(
            r#"{"layers":[
            {"weights":[[3,-2]],"bias":[0.5],"activation":"linear"}
        ]}"#,
        )
        .unwrap();
        let deep = Perceptron::<2>::parse(
            r#"{"layers":[
            {"weights":[[1,0],[0,1]],"bias":[0,0],"activation":"linear"},
            {"weights":[[1,0],[0,1]],"bias":[0,0],"activation":"linear"},
            {"weights":[[3,-2]],"bias":[0.5],"activation":"linear"}
        ]}"#,
        )
        .unwrap();
        for input in [[0.0, 0.0], [0.5, -1.0], [1.0, 2.0]] {
            assert_eq!(direct.score(input), deep.score(input));
        }
        assert_eq!(direct.score([1.0, 2.0]), -0.5);
        assert!(Perceptron::<2>::parse(r#"{"layers":[]}"#).is_err());
    }

    #[test]
    fn evaluates_hidden_layers_and_rejects_incompatible_shapes() {
        let model = Perceptron::<2>::parse(
            r#"{"layers":[
            {"weights":[[1,2],[-1,0]],"bias":[1,0],"activation":"relu"},
            {"weights":[[2,1]],"bias":[-1],"activation":"linear"}
        ]}"#,
        )
        .unwrap();
        assert_eq!(model.score([1.0, 2.0]), 11.0);
        assert!(
            Perceptron::<2>::parse(
                r#"{"layers":[{"weights":[[1]],"bias":[0],"activation":"linear"}]}"#
            )
            .is_err()
        );
        assert!(
            Perceptron::<2>::parse(
                r#"{"layers":[{"weights":[[1,0],[0,1]],"bias":[0,0],"activation":"linear"}]}"#
            )
            .is_err()
        );
    }

    #[test]
    fn trace_matches_score_for_linear_and_hidden_models() {
        let linear = Perceptron::<2>::parse(
            r#"{"layers":[{"weights":[[3.0,-2.0]],"bias":[0.5],"activation":"linear"}]}"#,
        )
        .unwrap();
        let t1 = linear.trace([1.0, 2.0]);
        assert_eq!(t1.score, linear.score([1.0, 2.0]));
        assert_eq!(t1.linear_weights, Some(vec![3.0, -2.0]));
        assert_eq!(t1.linear_bias, Some(0.5));
        assert_eq!(t1.layers.len(), 1);

        let deep = Perceptron::<2>::parse(
            r#"{"layers":[
            {"weights":[[1,2],[-1,0]],"bias":[1,0],"activation":"relu"},
            {"weights":[[2,1]],"bias":[-1],"activation":"linear"}
        ]}"#,
        )
        .unwrap();
        let t2 = deep.trace([1.0, 2.0]);
        assert_eq!(t2.score, deep.score([1.0, 2.0]));
        assert!(t2.linear_weights.is_none());
        assert_eq!(t2.layers.len(), 2);
        assert_eq!(t2.layers[0].activation, "relu");
        assert_eq!(t2.layers[0].outputs, vec![6.0, 0.0]);
    }
}
