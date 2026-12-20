//! Use spare construction time to maintain the economy and production lines.
//!
//! A construction turret can assist a factory indefinitely. The commander
//! and mobile builders can help a nearby stationary project only until
//! that structure finishes. In particular, neither follows a finished unit.

use super::{Native, Survey, Task, Unit, World, log_msg};
use crate::trace::{OrderRecord, Tracer};

/// Keep part of the build radius for the factory pad and engine snapping.
/// The order targets the factory, but the product can be off-center.
fn assist_radius(distance: f32) -> f32 {
    distance * 0.75
}

impl Survey {
    /// When metal is scarce, clear a valuable wreck within a short walk.
    /// A claim expires even if the feature disappears or pathfinding fails.
    /// Claims are shared by all workers and the commander.
    pub(super) fn recover_metal(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        if world.economy.metal >= 240.0 || !world.safe(builder.point, 90.0) {
            return false;
        }
        let target = ai
            .salvage(builder)
            .filter(|(id, point, _)| {
                !self.salvage_until.contains_key(id) && world.safe(*point, 120.0)
            })
            .map(|(id, point, metal)| (id, metal / (1.0 + builder.point.distance(point) / 200.0)))
            .max_by(|a, b| a.1.total_cmp(&b.1));
        let Some((feature, _)) = target else {
            return false;
        };
        self.salvage_until.insert(feature, frame + 20 * 30);
        if !ai.reclaim(builder, feature) {
            return false;
        }
        self.rest_until.insert(builder.id, frame + 2 * 30);
        log_msg(
            ai,
            tracer,
            frame,
            &format!("builder {} reclaiming feature {feature}", builder.id),
        );
        if tracer.enabled() {
            let order_id = tracer.next_order_id();
            tracer.order(
                frame,
                OrderRecord {
                    order_id,
                    decision_id,
                    unit_id: builder.id,
                    unit_key: tracer.unit_key(builder.id),
                    def_name: ai.name(builder.def),
                    order_type: "reclaim",
                    task: "RecoverMetal".into(),
                    target_def: None,
                    target_unit: Some(feature),
                    pos: Some([builder.point.x, builder.point.z]),
                    facing: None,
                },
            );
        }
        true
    }

    /// Choose the least supported busy factory near the builder. Place at
    /// most one new turret at a time and keep all exit corridors clear.
    pub(super) fn add_tower(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let Some(tower) = self.technology.support_tower else {
            return false;
        };
        if world.count(tower) >= world.economy.tower_limit()
            || self.work.values().any(|w| w.task == Task::FactorySupport)
            || world.economy.metal < 0.70 * ai.cost(tower, ai.metal) + 55.0
        {
            return false;
        }
        let radius = assist_radius(ai.build_distance(tower));
        let factory = world
            .team
            .iter()
            .filter(|unit| {
                unit.ready
                    && self.production_plant(unit.def)
                    && unit.point.distance(builder.point) < 900.0
                    && !ai.idle(**unit)
            })
            .min_by_key(|unit| {
                world
                    .team
                    .iter()
                    .filter(|u| u.def == tower && u.point.distance(unit.point) <= radius)
                    .count()
            });
        let Some(factory) = factory else { return false };
        let plan = self
            .plan_near(
                ai,
                tower,
                Task::FactorySupport,
                factory.point,
                &self.reserved_ground(),
            )
            .filter(|order| order.site.point.distance(factory.point) <= radius);
        self.issue_one(ai, builder, plan, frame, decision_id, tracer)
    }

    /// Recognize only the factories this survey actively manages.
    fn production_plant(&self, def: super::DefId) -> bool {
        self.kit.factory == def
            || self.kit.tech == Some(def)
            || self.technology.air_factory == Some(def)
    }

    /// Bind idle turrets to nearby active factories. A guard order survives
    /// the product's completion. When its factory dies the turret becomes
    /// available again without requiring a second assignment ledger.
    pub(super) fn assign_towers(
        &self,
        ai: &Native,
        world: &World,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let Some(def) = self.technology.support_tower else {
            return;
        };
        let radius = assist_radius(ai.build_distance(def));
        for &tower in world.team.iter().filter(|u| u.def == def && ai.idle(**u)) {
            let plant = world
                .team
                .iter()
                .filter(|u| {
                    u.ready
                        && self.production_plant(u.def)
                        && u.point.distance(tower.point) <= radius
                })
                .min_by(|a, b| {
                    a.point
                        .distance(tower.point)
                        .total_cmp(&b.point.distance(tower.point))
                });
            if let Some(&plant) = plant {
                if ai.assist_factory(tower, plant) {
                    log_msg(
                        ai,
                        tracer,
                        frame,
                        &format!("tower {} assisting factory {}", tower.id, plant.id),
                    );
                }
            }
        }
    }

    /// Convert excess energy into metal. Avoid sending distant workers
    /// home, and reserve at most one new converter at a time.
    pub(super) fn add_converter(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let Some(def) = self.technology.converter else {
            return false;
        };
        let limit = world.economy.converter_limit();
        limit > 0
            && builder.point.distance(self.base) < 650.0
            && world.count(def) < limit
            && !self.work.values().any(|work| work.task == Task::Converter)
            && self.build_near(
                ai,
                world,
                builder,
                def,
                Task::Converter,
                frame,
                decision_id,
                tracer,
            )
    }

    /// One repair on a damaged factory or defense already within build
    /// reach. This cannot pull an idle worker away from its local field.
    pub(super) fn repair_base(&self, ai: &Native, world: &World, builder: Unit) -> bool {
        let reach = ai.build_distance(builder.def);
        world
            .team
            .iter()
            .filter(|u| {
                u.ready
                    && u.point.distance(builder.point) <= reach
                    && (self.production_plant(u.def)
                        || (ai.speed(u.def) <= 0.0 && ai.combat_profile(u.def).dps > 0.0))
            })
            .find(|u| ai.health_fraction(u.id) < 0.72)
            .is_some_and(|u| ai.repair(builder.id, u.id))
    }

    /// Spend spare build power on a nearby major project. The original
    /// builder keeps responsibility for the foundation and all retry timers.
    /// An assistant gets a single repair with no follow-up queue.
    pub(super) fn assist_project(&self, ai: &Native, world: &World, builder: Unit) -> bool {
        if world.economy.low_power() || world.economy.metal < 270.0 {
            return false;
        }
        self.work
            .values()
            .filter(|work| {
                matches!(
                    work.task,
                    Task::Factory | Task::Tech | Task::Fusion | Task::AirFactory
                )
            })
            .filter_map(|work| world.unit(work.target?))
            .filter(|u| !u.ready && u.point.distance(builder.point) < 480.0)
            .min_by(|a, b| {
                a.point
                    .distance(builder.point)
                    .total_cmp(&b.point.distance(builder.point))
            })
            .is_some_and(|target| ai.repair(builder.id, target.id))
    }
}
