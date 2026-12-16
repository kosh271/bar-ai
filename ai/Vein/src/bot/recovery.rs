//! Protect the commander and recover production after interruptions.
//!
//! This child module can read the parent module's private Survey state.
//! `pub(super)` exposes operations to the parent only. Keeping the methods
//! on Survey lets one ledger own all pending orders and site reservations.

use super::{DefenseModels, Native, Point, Survey, Task, Unit, World, log_msg};
use crate::native::DefId;
use crate::strategy::hostile_distance;
use crate::trace::Tracer;

/// One visible enemy capable of damaging the opening factory. Radar blips
/// do not reveal a unit's type, so they never supply an invented range.
pub(super) struct Danger {
    point: Point,
    range: f32,
}

impl Danger {
    /// Resolve ranges once for this snapshot, outside the site search loop.
    pub(super) fn observed(ai: &Native, visible: &[Unit], factory: DefId) -> Vec<Self> {
        visible
            .iter()
            .filter(|unit| unit.ready)
            .filter_map(|unit| {
                let profile = ai.combat_profile_against(unit.def, factory);
                (profile.dps > 0.0).then_some(Self {
                    point: unit.point,
                    range: profile.range,
                })
            })
            .collect()
    }
}

/// Minimum distance outside every known attack radius. The positive margin
/// leaves time for a moving enemy to approach during construction.
fn clearance(dangers: &[Danger], point: Point) -> f32 {
    dangers
        .iter()
        .map(|danger| danger.point.distance(point) - danger.range)
        .fold(f32::INFINITY, f32::min)
}

impl World {
    /// A negative margin would permit building within observed range.
    pub(super) fn safe(&self, point: Point, margin: f32) -> bool {
        clearance(&self.dangers, point) >= margin
    }
}

impl Survey {
    /// At this separation the first enemy can arrive while a constructor
    /// is still being built. Use the initial estimate even in fog.
    pub(super) fn close_start(&self) -> bool {
        hostile_distance(self.base, &self.expected) < 1_100.0
    }

    /// Rebuild after a loss even if the first worker never finished. The
    /// active task protects the walk to the site before a foundation exists.
    /// A short delay after a destroyed foundation gives defenders time to act.
    pub(super) fn restore_factory(
        &mut self,
        ai: &Native,
        world: &World,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if frame < self.next_restoration
            || self.work.values().any(|w| w.task == Task::Factory)
            || world.ready(self.kit.factory).is_some()
        {
            return;
        }
        let builder = world
            .team
            .iter()
            .filter(|u| {
                (u.id == self.commander || u.def == self.kit.constructor) && self.available(ai, **u)
            })
            .min_by(|a, b| {
                a.point
                    .distance(self.base)
                    .total_cmp(&b.point.distance(self.base))
            });
        let Some(&builder) = builder else { return };
        if world.count(self.kit.factory) > 0 {
            self.resume_plant(ai, world, builder, frame, None, tracer);
        } else if !self.build_near(
            ai,
            world,
            builder,
            self.kit.factory,
            Task::Factory,
            frame,
            None,
            tracer,
        ) {
            // Searching several rings and four facings is the expensive path.
            self.next_restoration = frame + 5 * 30;
        }
    }

    /// Recover an incomplete plant after its owner died or stopped working.
    /// Revalidate the exit using the same logic as new construction. Only
    /// the exact surviving foundation can consume this repair order.
    pub(super) fn resume_plant(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        if self.abandoned.is_empty() {
            return false;
        }
        for (definition, task) in [
            (Some(self.kit.factory), Task::Factory),
            (self.kit.tech, Task::Tech),
            (self.technology.air_factory, Task::AirFactory),
        ] {
            let Some(def) = definition else { continue };
            let Some(unit) = self.resumable(def, self.base, crate::placement::FACTORY_RANGE) else {
                continue;
            };
            if !world.safe(unit.point, 80.0) || !ai.build_options(builder.def).contains(&def) {
                continue;
            }
            let plan = self
                .plan_factory(ai, world, builder, def, task, &self.reserved_exits())
                .filter(|order| order.target == Some(unit.id));
            if self.issue_one(ai, builder, plan, frame, decision_id, tracer) {
                return true;
            }
        }
        false
    }

    /// The commander still favors contested fields within the home half of
    /// the map. Leave deeper expansion to replaceable workers. A nearby raid
    /// temporarily shrinks the patrol radius so the base stays protected.
    pub(super) fn commander_can_expand(&self, world: &World, point: Point, frame: i32) -> bool {
        if frame < self.commander_rest_until || !world.safe(point, 60.0) {
            return false;
        }
        let frontier = 0.52 * hostile_distance(self.base, &self.expected);
        let radius = if !self.close_start() && world.safe(self.base, 450.0) {
            frontier.clamp(850.0, 2_100.0)
        } else {
            420.0
        };
        self.base.distance(point) <= radius
    }

    /// Pull a vulnerable constructor away from an unsafe expansion.
    /// Leave near-complete work alone unless the builder itself is in range.
    /// The site cooldown also applies to other workers, so a second one
    /// will not immediately walk into the same contact after it leaves sight.
    pub(super) fn protect_workers(
        &mut self,
        ai: &Native,
        world: &World,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if world.dangers.is_empty() {
            return;
        }
        for &builder in world
            .team
            .iter()
            .filter(|u| u.ready && u.def == self.kit.constructor)
        {
            let Some(work) = self.work.get(&builder.id) else {
                continue;
            };
            let Task::Expansion(index) = work.task else {
                continue;
            };
            let attacked = !world.safe(builder.point, 50.0);
            if builder.point.distance(self.base) < 480.0
                || (!attacked && (work.build_progress > 0.80 || world.safe(work.point, 160.0)))
            {
                continue;
            }
            if !ai.move_to(builder.id, self.base) {
                continue;
            }
            if let Some(unit) = work
                .target
                .and_then(|id| world.unit(id))
                .filter(|u| !u.ready)
            {
                self.abandoned.insert(unit.id, unit);
            }
            self.work.remove(&builder.id);
            self.retry_spot.insert(index, frame + 45 * 30);
            self.rest_until.insert(builder.id, frame + 5 * 30);
            log_msg(
                ai,
                tracer,
                frame,
                &format!("worker {} withdrawing from deposit {index}", builder.id),
            );
        }
    }

    /// Recall an exposed commander instead of sending it through a raid.
    /// Only interrupt our own expansion queue. Opening builds and the first
    /// constructor assist have their own completion protocol.
    pub(super) fn protect_commander(
        &mut self,
        ai: &Native,
        world: &World,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let Some(unit) = world.unit(self.commander) else {
            return;
        };
        if !self.first_constructor_finished
            || frame < self.commander_rest_until
            || world.dangers.is_empty()
            || unit.point.distance(self.base) < 340.0
        {
            return;
        }
        let wounded = ai.health_fraction(unit.id) < 0.55 && !world.safe(unit.point, 320.0);
        let home_invaded = !world.safe(self.base, 260.0) && unit.point.distance(self.base) > 720.0;
        if !(wounded || home_invaded) {
            return;
        }
        let expanding = self
            .work
            .get(&unit.id)
            .is_some_and(|w| matches!(w.task, Task::Expansion(_)));
        if (!expanding && !self.available(ai, unit)) || !ai.move_to(unit.id, self.base) {
            return;
        }
        // The unshifted move supersedes the command queue in Recoil.
        // Release matching reservations only after the engine accepts it.
        for order in self
            .work
            .remove(&unit.id)
            .into_iter()
            .chain(self.commander_queue.drain(..))
        {
            if let Some(partial) = order
                .target
                .and_then(|id| world.unit(id))
                .filter(|u| !u.ready)
            {
                self.abandoned.insert(partial.id, partial);
            }
        }
        self.commander_rest_until = frame + 30 * 30;
        self.rest_until.insert(unit.id, frame + 3 * 30);
        log_msg(
            ai,
            tracer,
            frame,
            &format!("commander returning home wounded={wounded} home_invaded={home_invaded}"),
        );
    }

    /// With a raid in progress, give the commander first refusal on local
    /// defense. The planner checks the next slot against the current
    /// builder's menu before advancing a pending template.
    pub(super) fn secure_home(
        &mut self,
        ai: &Native,
        world: &World,
        model: &DefenseModels,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let Some(commander) = world
            .unit(self.commander)
            .filter(|&unit| unit.point.distance(self.base) < 650.0 && self.available(ai, unit))
        else {
            return;
        };
        self.defend(ai, world, model, commander, frame, None, tracer);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_distant_long_range_threat_can_rule_out_a_rebuild_site() {
        let site = Point { x: 500.0, z: 0.0 };
        assert!(clearance(&[], site).is_infinite());
        let dangers = [
            Danger {
                point: Point { x: 200.0, z: 0.0 },
                range: 100.0,
            },
            Danger {
                point: Point { x: 1200.0, z: 0.0 },
                range: 760.0,
            },
        ];
        assert_eq!(clearance(&dangers, site), -60.0);
    }
}
