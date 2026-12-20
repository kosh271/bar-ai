//! Teching up: judge when, order the T2 plant, then hurry it and its advanced
//! constructors along. What those constructors then build is in `industry.rs`.

use super::{DefId, Native, Survey, Task, Unit, World, log_msg};
use crate::tech_model::{self, FEATURES, TechModel};
use crate::trace::{DecisionRecord, PerceptronCandidate, PerceptronEval, Tracer};

/// Enemy combat units this close to our base or an extractor press on us.
const PRESSURE_RADIUS: f32 = 1_200.0;
/// From this frame the plant is ordered however weak the energy income is.
const OVERDUE_FRAME: i32 = 16 * 60 * 30;
/// Builders this close help with the plant and its advanced constructors.
const ASSIST_RADIUS: f32 = 600.0;

impl Survey {
    /// Update the pressure estimate and, until it says go, ask the tech model.
    /// The answer is kept once given, so a later attack cannot withdraw it.
    pub(super) fn review_tech(
        &mut self,
        ai: &Native,
        world: &World,
        model: &TechModel,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let holdings: Vec<_> = world
            .team
            .iter()
            .filter(|unit| unit.def == self.kit.mex || ai.is_extractor(unit.def))
            .map(|unit| unit.point)
            .chain([self.base])
            .collect();
        let enemy_metal: f32 = world
            .visible
            .iter()
            .filter(|enemy| {
                ai.speed(enemy.def) > 0.0
                    && ai.combat_profile(enemy.def).dps > 0.0
                    && holdings
                        .iter()
                        .any(|point| point.distance(enemy.point) <= PRESSURE_RADIUS)
            })
            .map(|enemy| ai.cost(enemy.def, ai.metal))
            .sum();
        let ours = world.team.iter().map(|unit| {
            let value = ai.cost(unit.def, ai.metal) * ai.health_fraction(unit.id);
            (unit.id, value)
        });
        self.pressure.observe(frame, ours, enemy_metal);
        if self.tech_approved {
            return;
        }
        let inputs = tech_model::inputs(frame, self.pressure.level());
        self.tech_score = model.score(inputs);
        if self.tech_score < 0.0 {
            return;
        }
        self.tech_approved = true;
        let summary = format!(
            "tech up approved score={:.2} pressure={:.2}",
            self.tech_score,
            self.pressure.level()
        );
        log_msg(ai, tracer, frame, &summary);
        if tracer.enabled() {
            let decision_id = tracer.next_decision_id();
            tracer.decision(
                frame,
                DecisionRecord {
                    decision_id,
                    category: "tech",
                    actor_id: None,
                    actor_key: None,
                    pos: Some([self.base.x, self.base.z]),
                    outcome: "accepted",
                    summary,
                    cascade: Vec::new(),
                    perceptrons: vec![PerceptronEval {
                        model: "tech",
                        feature_names: FEATURES.to_vec(),
                        candidates: vec![PerceptronCandidate {
                            label: "tech_up".into(),
                            threshold: Some(0.0),
                            accepted: true,
                            note: None,
                            trace: model.trace(inputs),
                        }],
                    }],
                    vetoes: Vec::new(),
                    test_fixture: None,
                },
            );
        }
    }

    /// Order the single T2 plant once approved. Energy income is asked for
    /// first, but not once it is overdue. No metal bank is asked for: a busy
    /// factory spends metal as it arrives, so the bank would not build up.
    #[allow(clippy::too_many_arguments)]
    pub(super) fn start_primary_t2(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let def = self.kit.tech.filter(|&id| {
            let powered = world.economy.energy_income >= 85.0;
            self.tech_approved
                && (powered || frame >= OVERDUE_FRAME)
                && world.count(id) == 0
                && !self.work.values().any(|work| work.task == Task::Tech)
        });
        def.is_some_and(|def| {
            self.build_near(
                ai,
                world,
                builder,
                def,
                Task::Tech,
                frame,
                decision_id,
                tracer,
            )
        })
    }

    /// Lend build power to an unfinished T2 plant or advanced constructor.
    pub(super) fn assist_tech(&self, ai: &Native, world: &World, builder: Unit) -> bool {
        if world.economy.low_power() {
            return false;
        }
        let tech: [Option<DefId>; 2] = [self.kit.tech, self.technology.advanced_constructor];
        world
            .team
            .iter()
            .filter(|unit| !unit.ready && tech.contains(&Some(unit.def)))
            .find(|unit| unit.point.distance(builder.point) <= ASSIST_RADIUS)
            .is_some_and(|unit| ai.repair(builder.id, unit.id))
    }
}
