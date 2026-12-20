//! Simulate the commander opening before sending the first build command.

use super::{
    FactoryKind, Native, Opening, Planned, Rect, STRONG_AVERAGE_WIND, Survey, Task, Unit, World,
    log_msg, strategy,
};
use crate::trace::{BranchStep, DecisionRecord, Tracer};
use std::collections::BTreeSet;
use std::collections::VecDeque;

impl Opening {
    /// Count post-factory generators from mean wind. The tuple contains
    /// wind turbines followed by solar collectors. Naval openings use tides.
    pub(super) fn power_batch(average_wind: f32, can_build_wind: bool) -> (u8, u8) {
        let wind = if !can_build_wind || average_wind <= 3.0 {
            0
        } else if average_wind <= 5.0 {
            1
        } else if average_wind <= STRONG_AVERAGE_WIND {
            2
        } else if average_wind <= 10.0 {
            3
        } else {
            4
        };
        let solar = if average_wind > STRONG_AVERAGE_WIND {
            0
        } else if wind >= 2 {
            1
        } else {
            2
        };
        (wind, solar)
    }

    /// Preview one transition on a copy. The live state advances only when
    /// reconciliation confirms the corresponding building has completed.
    pub(super) fn next(self, uncovered: Option<usize>) -> Option<Task> {
        match (self, uncovered) {
            (Self::Cover { since_solar: 2, .. }, _)
            | (Self::Cover { since_solar: 1, .. }, None)
            | (
                Self::Cover {
                    made_solar: false, ..
                },
                None,
            ) => Some(Task::Solar),
            (Self::Cover { .. }, Some(index)) => Some(Task::Mex(index)),
            (Self::Cover { .. } | Self::Factory, None) => Some(Task::Factory),
            (Self::Factory, _) => Some(Task::Factory),
            (Self::Power { wind: 1.., .. }, _) => Some(Task::PowerWind),
            (Self::Power { solar: 1.., .. }, _) => Some(Task::PowerSolar),
            (Self::Tidal, _) => Some(Task::PowerTidal),
            (Self::PlanPower | Self::Power { .. } | Self::Done, _) => None,
        }
    }

    /// Advance a compatible phase and ignore unrelated field work.
    pub(super) fn completed(&mut self, task: Task) {
        match (*self, task) {
            (
                Self::Cover {
                    since_solar,
                    made_solar,
                },
                Task::Mex(_),
            ) => {
                *self = Self::Cover {
                    since_solar: since_solar + 1,
                    made_solar,
                };
            }
            (Self::Cover { .. }, Task::Solar) => {
                *self = Self::Cover {
                    since_solar: 0,
                    made_solar: true,
                }
            }
            (Self::Cover { .. } | Self::Factory, Task::Factory) => *self = Self::PlanPower,
            (
                Self::Power {
                    wind: wind @ 1..,
                    solar,
                },
                Task::PowerWind,
            ) => self.set_power(wind - 1, solar),
            (
                Self::Power {
                    wind,
                    solar: solar @ 1..,
                },
                Task::PowerSolar,
            ) => self.set_power(wind, solar - 1),
            (Self::Tidal, Task::PowerTidal) => *self = Self::Done,
            _ => (),
        }
    }

    /// Collapse an empty power batch immediately so the factory can resume.
    pub(super) fn set_power(&mut self, wind: u8, solar: u8) {
        *self = if wind == 0 && solar == 0 {
            Self::Done
        } else {
            Self::Power { wind, solar }
        };
    }
}

/// Return a permutation of plan indices plus the original and improved cost.
/// Row zero represents the commander. Other rows correspond to plan indices
/// offset by one. Only orders with interchangeable tasks may trade places.
/// This local search can shorten travel without promising a global optimum.
pub(super) fn optimize_route(plan: &[Planned], costs: &[Vec<f32>]) -> (Vec<usize>, f32, f32) {
    let mut route: Vec<_> = (0..plan.len()).collect();
    let distance_of = |route: &[usize]| {
        let mut previous = 0;
        route
            .iter()
            .map(|&i| {
                let cost = costs[previous][i + 1];
                previous = i + 1;
                cost
            })
            .sum::<f32>()
    };
    let interchangeable = |a, b| {
        matches!(
            (a, b),
            (Task::Mex(_), Task::Mex(_))
                | (Task::Solar, Task::Solar)
                | (
                    Task::PowerWind | Task::PowerSolar,
                    Task::PowerWind | Task::PowerSolar
                )
                | (Task::Expansion(_), Task::Expansion(_))
        )
    };
    let original = distance_of(&route);
    let mut distance = original;
    loop {
        let mut best = None;
        for i in 0..plan.len() {
            for j in i + 1..plan.len() {
                if interchangeable(plan[route[i]].task, plan[route[j]].task) {
                    route.swap(i, j);
                    let candidate = distance_of(&route);
                    route.swap(i, j);
                    if candidate + 0.1 < distance {
                        distance = candidate;
                        best = Some((i, j));
                    }
                }
            }
        }
        let Some((i, j)) = best else { break };
        route.swap(i, j);
    }
    (route, original, distance)
}

impl Survey {
    /// Select the power batch appropriate for this factory and map.
    pub(super) fn power_opening(&self, ai: &Native) -> Opening {
        if self.kit.kind == FactoryKind::Water {
            return if self.kit.tide.is_some() {
                Opening::Tidal
            } else {
                Opening::Done
            };
        }
        let average_wind = ai.average_wind();
        let (wind, solar) = Opening::power_batch(average_wind, self.kit.wind.is_some());
        let mut opening = Opening::Done;
        // A close start cannot leave the factory waiting through four
        // generators. Keep the same wind policy but release it earlier.
        if self.close_start() {
            opening.set_power(wind.min(2), solar.min(1));
        } else {
            opening.set_power(wind, solar);
        }
        opening
    }

    /// Build the longest feasible prefix of the remaining opening. Work with
    /// a copy of the phase so an unaccepted order never counts as completed.
    pub(super) fn open(
        &mut self,
        ai: &Native,
        world: &World,
        commander: Unit,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if self.opening == Opening::Factory && world.ready(self.kit.factory).is_some() {
            self.opening = self.power_opening(ai);
        }
        let mut phase = self.opening;
        let mut reserved = self.reserved_ground();
        // Entries past this index belong to the batch being planned here.
        let standing = reserved.len();
        let mut mexes = self.opening_mexes(ai, world, commander, frame, &mut reserved, tracer);
        let needs_factory = matches!(phase, Opening::Cover { .. } | Opening::Factory);
        let factory = needs_factory
            .then(|| {
                self.plan_factory(
                    ai,
                    world,
                    commander,
                    self.kit.factory,
                    Task::Factory,
                    &reserved[standing..],
                )
            })
            .flatten();
        if let Some(factory) = factory {
            reserved.push(ai.footprint(factory.def, factory.site));
            if let Some(exit) = factory.exit {
                reserved.push(exit.area);
                reserved.extend(self.corridor_of(&exit, &mut BTreeSet::new()));
            }
        }

        let mut orders = Vec::new();
        let mut from = commander.point;
        while let Some(task) = phase.next(mexes.front().and_then(|order| order.task.deposit())) {
            let order = match task {
                Task::Mex(_) => mexes.pop_front(),
                Task::Factory => factory,
                Task::Solar | Task::PowerWind | Task::PowerSolar | Task::PowerTidal => {
                    let def = match task {
                        Task::PowerWind => self.kit.wind,
                        Task::PowerTidal => self.kit.tide,
                        // The opening state counts one generator per pair of
                        // extractors. At sea that generator must float.
                        Task::Solar if self.kit.kind == FactoryKind::Water => self.kit.tide,
                        _ => Some(self.kit.solar),
                    };
                    def.and_then(|def| self.plan_near(ai, def, task, from, &reserved))
                }
                _ => unreachable!("only opening tasks are planned here"),
            };
            if let Some(order) = order {
                if !matches!(task, Task::Mex(_) | Task::Factory) {
                    reserved.push(ai.footprint(order.def, order.site));
                }
                from = order.site.point;
                orders.push(order);
            } else if matches!(task, Task::PowerWind | Task::PowerSolar | Task::PowerTidal) {
                log_msg(
                    ai,
                    tracer,
                    frame,
                    &format!("skipped {task:?} due to unavailable placement"),
                );
            } else {
                if frame % 300 == 0 {
                    log_msg(
                        ai,
                        tracer,
                        frame,
                        &format!("waiting for a build site for {task:?}"),
                    );
                }
                break;
            }
            phase.completed(task);
            if phase == Opening::PlanPower {
                phase = self.power_opening(ai);
            }
        }

        if orders.is_empty() {
            self.opening = phase;
        } else {
            let decision_id = tracer.enabled().then(|| {
                let id = tracer.next_decision_id();
                let summary = format!(
                    "opening batch ({} orders) phase={:?}",
                    orders.len(),
                    self.opening
                );
                let steps = orders
                    .iter()
                    .map(|order| BranchStep {
                        name: "opening_step",
                        status: "accepted",
                        reason: format!(
                            "{:?} {} at ({:.0},{:.0})",
                            order.task,
                            ai.name(order.def),
                            order.site.point.x,
                            order.site.point.z
                        ),
                    })
                    .collect();
                tracer.decision(
                    frame,
                    DecisionRecord {
                        decision_id: id,
                        category: "opening",
                        actor_id: Some(commander.id),
                        actor_key: Some(tracer.unit_key(commander.id)),
                        pos: Some([commander.point.x, commander.point.z]),
                        outcome: "accepted",
                        summary,
                        cascade: steps,
                        perceptrons: Vec::new(),
                        vetoes: Vec::new(),
                        test_fixture: None,
                    },
                );
                id
            });
            self.issue_commander_plan(ai, commander, &orders, frame, decision_id, tracer);
        }
    }

    /// Reserve feasible sites in the opening cluster in rough travel order.
    /// The final route optimizer can swap the compatible orders later.
    pub(super) fn opening_mexes(
        &mut self,
        ai: &Native,
        world: &World,
        commander: Unit,
        frame: i32,
        reserved: &mut Vec<Rect>,
        tracer: &mut Tracer,
    ) -> VecDeque<Planned> {
        let mut result = VecDeque::new();
        let Some(cluster) = self
            .opening_cluster
            .filter(|_| matches!(self.opening, Opening::Cover { .. }))
        else {
            return result;
        };
        let mut uncovered: Vec<_> = self.clusters[cluster]
            .deposits
            .iter()
            .copied()
            .filter(|&index| {
                !self.blocked_in_opening.contains(&index)
                    && self.available_deposit(world, index, frame)
            })
            .collect();
        let mut from = commander.point;
        while !uncovered.is_empty() {
            let score = |index: usize| {
                let spot = self.spots[index];
                let danger = 1.0
                    - (strategy::hostile_distance(spot.point, &world.hostiles) / 2_400.0).min(1.0);
                from.distance(spot.point) / ((1.0 + 0.5 * danger) * spot.income.sqrt())
            };
            let next = uncovered
                .iter()
                .enumerate()
                .min_by(|&(_, a), &(_, b)| score(*a).total_cmp(&score(*b)))
                .map(|(i, _)| i)
                .unwrap();
            let index = uncovered.swap_remove(next);
            if let Some(order) = self.plan_mex(ai, index, Task::Mex(index), reserved) {
                from = order.site.point;
                reserved.push(ai.footprint(order.def, order.site));
                result.push_back(order);
            } else {
                self.blocked_in_opening.insert(index);
                log_msg(
                    ai,
                    tracer,
                    frame,
                    &format!("opening deposit {index} temporarily unavailable"),
                );
            }
        }
        result
    }
}
