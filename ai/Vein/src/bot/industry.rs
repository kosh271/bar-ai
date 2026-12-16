//! Factory queues, milestone checks, extractor upgrades and air production.

use super::{
    AIR_FEATURE_NAMES, AirInputs, AirModel, DefId, Line, Native, ORDER_SETTLE_FRAMES, Opening,
    Planned, Rect, Site, Strategy, Survey, Task, Unit, World, log_msg,
};
use crate::trace::{
    BranchStep, DecisionRecord, OrderRecord, PerceptronCandidate, PerceptronEval, Tracer,
};
use serde_json::json;

impl Survey {
    /// Restore the workforce first. Expand it only after a combat unit
    /// exists, so replacing losses cannot indefinitely postpone protection.
    pub(super) fn produce(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        factory: Unit,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if !ai.idle(factory) {
            return;
        }
        let workers = world.count(self.kit.constructor);
        let line = self.kit.basic_line;
        if self.kit.kind == super::FactoryKind::Air && self.first_constructor_finished {
            if let Some(fighter) = line.missing_escort(
                world.enemy_air.is_some(),
                workers,
                frame,
                |def| world.count(def),
                |def| self.production_requests.get(&(factory.id, def)).copied(),
            ) {
                // Recovery shares the first worker's exemption from normal
                // funding checks. Recoil charges construction over time.
                self.request_production(ai, factory, fighter, frame, "air_escort", tracer);
                return;
            }
        }
        let protected = line.protected(|def| world.count(def) > 0);
        let want_worker = workers < world.economy.workers()
            && protected
            && world.economy.can_produce(ai, self.kit.constructor);
        if workers == 0 || want_worker {
            self.request_production(
                ai,
                factory,
                self.kit.constructor,
                frame,
                "constructor",
                tracer,
            );
        } else if self.first_constructor_finished {
            let limit = world.economy.force_limit(strategy.combat_target);
            let line = line.early_line(self.kit.kind, frame);
            self.reinforce(ai, world, factory, line, limit, frame, tracer);
        }
    }

    /// Issue at most one reinforcement to an idle plant. A pending order
    /// can take more than one update to appear in Recoil's command queue.
    #[allow(clippy::too_many_arguments)]
    fn reinforce(
        &mut self,
        ai: &Native,
        world: &World,
        factory: Unit,
        line: Line,
        limit: usize,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if !ai.idle(factory)
            || self
                .production_requests
                .iter()
                .any(|(&(id, _), &when)| id == factory.id && frame - when < ORDER_SETTLE_FRAMES)
        {
            return;
        }
        if let Some(def) = line
            .next(limit, world.enemy_air.is_some(), |id| world.count(id))
            .filter(|&id| world.economy.can_produce(ai, id))
        {
            self.request_production(ai, factory, def, frame, "reinforce", tracer);
        }
    }

    /// Queue the first orders as soon as a factory foundation exists.
    /// Only the original opening needs WAIT while the commander adds power.
    pub(super) fn preload_factory(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        factory: Unit,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if self.preloaded_factory == Some(factory.id) {
            return;
        }
        if self.opening != Opening::Done
            && world.unit(self.commander).is_some()
            && self.held_factory != Some(factory.id)
        {
            if !ai.waiting(factory.id) && !ai.toggle_wait(factory.id) {
                return;
            }
            self.held_factory = Some(factory.id);
        }
        let constructor = self.kit.constructor;
        if world.count(constructor) == 0 && !ai.has_production(factory.id, constructor) {
            if !ai.build(factory.id, constructor, None) {
                return;
            }
            self.production_requests
                .insert((factory.id, constructor), frame);
            log_msg(
                ai,
                tracer,
                frame,
                &format!(
                    "queued opening production {} factory={} factory_ready={}",
                    ai.name(constructor),
                    factory.id,
                    factory.ready,
                ),
            );
        }
        // In a close naval start both economies are already within
        // scouting distance. The scout cannot engage submerged targets.
        let line = self.kit.basic_line;
        let opener = if self.kit.kind == super::FactoryKind::Water && self.close_start() {
            line.main.or(line.opening())
        } else {
            line.opening()
        };
        if let Some(fighter) = opener.filter(|&def| {
            world.count(def) < strategy.combat_target && !ai.has_production(factory.id, def)
        }) {
            if !ai.build(factory.id, fighter, None) {
                return;
            }
            log_msg(
                ai,
                tracer,
                frame,
                &format!(
                    "queued opening production {} factory={} factory_ready={}",
                    ai.name(fighter),
                    factory.id,
                    factory.ready,
                ),
            );
        }
        self.preloaded_factory = Some(factory.id);
    }

    /// Repair the first unfinished constructor, then release the commander.
    /// A repair targets this unit only during construction and never guards it.
    pub(super) fn finish_first_constructor(
        &mut self,
        ai: &Native,
        world: &World,
        commander: Option<Unit>,
        finished: Option<Unit>,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if let Some(finished) = finished {
            if let (Some(commander), Some(_)) = (commander, self.assisting_construction.take()) {
                ai.stop(commander.id);
            }
            self.first_constructor_finished = true;
            log_msg(
                ai,
                tracer,
                frame,
                &format!("first constructor finished unit={}", finished.id),
            );
            return;
        }
        let Some(commander) = commander.filter(|&unit| self.available(ai, unit)) else {
            return;
        };
        let Some(target) = world
            .team
            .iter()
            .find(|unit| unit.def == self.kit.constructor && !unit.ready)
        else {
            return;
        };
        if self.assisting_construction == Some(target.id) {
            return;
        }
        if ai.repair(commander.id, target.id) {
            self.assisting_construction = Some(target.id);
            log_msg(
                ai,
                tracer,
                frame,
                &format!(
                    "ordered commander {} to assist construction of first constructor {} progress={:.3}",
                    commander.id,
                    target.id,
                    ai.build_progress(target.id),
                ),
            );
        }
    }

    /// Reserve a single advanced plant when distance, time and funding allow.
    /// The storage cap keeps the threshold reachable on small economies.
    #[allow(clippy::too_many_arguments)]
    pub(super) fn start_primary_t2(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let def = self.kit.tech.filter(|&id| {
            frame >= strategy.tech_frame
                && world.count(id) == 0
                && !self.work.values().any(|w| w.task == Task::Tech)
                && world.economy.metal
                    >= (strategy.tech_metal_fraction * ai.cost(id, ai.metal))
                        .min(0.85 * ai.capacity(ai.metal))
                && world.economy.energy_income >= 85.0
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

    /// Submit one unshifted factory order. The (factory, definition) key
    /// bridges the delay before Recoil exposes it in the production queue.
    fn request_production(
        &mut self,
        ai: &Native,
        factory: Unit,
        def: DefId,
        frame: i32,
        reason: &'static str,
        tracer: &mut Tracer,
    ) -> bool {
        let key = (factory.id, def);
        // Factory orders append on their own. Recoil treats Shift here as "build five".
        if ai.has_production(factory.id, def)
            || self
                .production_requests
                .get(&key)
                .is_some_and(|&when| frame - when < ORDER_SETTLE_FRAMES)
            || !ai.build(factory.id, def, None)
        {
            return false;
        }
        self.production_requests.insert(key, frame);
        let unit_name = ai.name(def);
        log_msg(
            ai,
            tracer,
            frame,
            &format!(
                "queued development production {} factory={} ready={}",
                unit_name, factory.id, factory.ready
            ),
        );
        if tracer.enabled() {
            let decision_id = tracer.next_decision_id();
            tracer.decision(
                frame,
                DecisionRecord {
                    decision_id,
                    category: "production",
                    actor_id: Some(factory.id),
                    actor_key: Some(tracer.unit_key(factory.id)),
                    pos: Some([factory.point.x, factory.point.z]),
                    outcome: "accepted",
                    summary: format!("{reason}: queue {unit_name} at {}", ai.name(factory.def)),
                    cascade: vec![BranchStep {
                        name: reason,
                        status: "accepted",
                        reason: format!("queued {unit_name}"),
                    }],
                    perceptrons: Vec::new(),
                    vetoes: Vec::new(),
                    test_fixture: None,
                },
            );
            let order_id = tracer.next_order_id();
            tracer.order(
                frame,
                OrderRecord {
                    order_id,
                    decision_id: Some(decision_id),
                    unit_id: factory.id,
                    unit_key: tracer.unit_key(factory.id),
                    def_name: ai.name(factory.def),
                    order_type: "produce",
                    task: format!("Produce({reason})"),
                    target_def: Some(unit_name),
                    target_unit: None,
                    pos: Some([factory.point.x, factory.point.z]),
                    facing: None,
                },
            );
        }
        true
    }

    /// Preload the advanced constructor, keep the primary line busy and
    /// evaluate the air milestones using completed initial extractors only.
    pub(super) fn progress_technology(
        &mut self,
        ai: &Native,
        world: &World,
        air: &AirModel,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let primary = self.kit.tech.and_then(|def| {
            world
                .ready(def)
                .or_else(|| world.team.iter().find(|unit| unit.def == def).copied())
        });
        let Some(primary) = primary else { return };
        let advanced = self.technology.advanced_constructor;
        if let Some(def) = advanced.filter(|&id| world.count(id) == 0) {
            self.request_production(ai, primary, def, frame, "advanced_constructor", tracer);
        }
        if !primary.ready {
            return;
        }
        if let Some(line) = self.kit.advanced_line {
            let limit = (world.economy.force_limit(6) / 2).max(4);
            self.reinforce(ai, world, primary, line, limit, frame, tracer);
        }
        let initial = self
            .opening_cluster
            .map(|i| self.clusters[i].deposits.as_slice())
            .unwrap_or_default();
        let tolerance = ai.extractor_radius().clamp(24.0, 64.0);
        let upgraded =
            self.technology
                .completed_mexes(&world.team, &self.spots, initial, tolerance);
        let missing: Vec<_> = initial
            .iter()
            .copied()
            .filter(|i| !upgraded.contains(i))
            .collect();
        let input = AirInputs {
            starting_t2_ready: primary.ready,
            initial_deposit_count: initial.len(),
            completed_t2_mexes: upgraded.len(),
            metal_surplus: (world.economy.metal - 125.0).max(0.0),
            energy_surplus: (world.economy.energy - 400.0).max(0.0),
        };
        // The milestone decision starts the program once. Replacement
        // plants and aircraft continue after the first program is active.
        let air_score = if self.air_started {
            Some(air.score(&input))
        } else {
            air.start_score(&input)
        };
        if tracer.enabled() {
            let trace = air.trace(&input);
            self.last_air_eval = Some(json!({
                "starting_t2_ready": input.starting_t2_ready,
                "completed_t2_mexes": input.completed_t2_mexes,
                "initial_deposit_count": input.initial_deposit_count,
                "metal_surplus": input.metal_surplus,
                "energy_surplus": input.energy_surplus,
                "score": trace.score,
                "eligible": air_score.is_some(),
            }));
        }
        if let Some(score) = air_score {
            self.start_air(ai, world, air, &input, score, frame, tracer);
        }
        if let Some(builder) = advanced
            .and_then(|def| world.ready(def))
            .filter(|&unit| self.available(ai, unit))
        {
            if missing.is_empty() {
                self.develop_advanced(ai, world, builder, tolerance, frame, tracer);
            } else {
                for index in missing {
                    if self.upgrade_extractor(ai, world, builder, index, tolerance, frame, tracer) {
                        break;
                    }
                }
            }
        }
    }

    /// Once the initial field is complete, convert spare metal into one
    /// fusion plant and safer nearby upgrades. Check at six-second intervals
    /// because each T2 project takes much longer than a normal update.
    fn develop_advanced(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        tolerance: f32,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if frame % 180 != 0 || world.economy.low_power() {
            return;
        }
        let economy = world.economy;
        if let Some(fusion) = self.technology.fusion.filter(|&def| {
            world.count(def) == 0
                && economy.metal_income >= 23.0
                && economy.energy_income >= 155.0
                && economy.energy_income < 540.0
                && economy.metal >= 0.35 * ai.cost(def, ai.metal)
        }) {
            if self.build_near(
                ai,
                world,
                builder,
                fusion,
                Task::Fusion,
                frame,
                None,
                tracer,
            ) {
                return;
            }
        }
        if economy.metal < 350.0 || economy.energy_income < 145.0 {
            return;
        }
        // Start from owned basic extractors. A free field belongs to the
        // cheaper T1 workers, and an ally's extractor must never be replaced.
        let mut candidates = Vec::new();
        for unit in world
            .team
            .iter()
            .filter(|u| u.ready && u.def == self.kit.mex)
        {
            if unit.point.distance(self.base) > 2_400.0 || !world.safe(unit.point, 480.0) {
                continue;
            }
            if let Some(index) =
                crate::strategy::nearest_deposit(&self.spots, unit.point, tolerance)
            {
                let score =
                    self.spots[index].income / (1.0 + builder.point.distance(unit.point) / 600.0);
                candidates.push((index, score));
            }
        }
        candidates.sort_by(|a, b| b.1.total_cmp(&a.1));
        for (index, _) in candidates.into_iter().take(6) {
            if self.upgrade_extractor(ai, world, builder, index, tolerance, frame, tracer) {
                break;
            }
        }
    }

    /// Yield space needed for future T2 extractors. The iterator borrows
    /// the survey and engine for the same lifetime, so it can read sites
    /// on demand without copying the entire deposit list.
    pub(super) fn initial_upgrade_space<'a>(
        &'a self,
        ai: &'a Native,
    ) -> impl Iterator<Item = Rect> + 'a {
        self.opening_cluster
            .iter()
            .flat_map(|&i| &self.clusters[i].deposits)
            .filter_map(move |&index| {
                let site = Site {
                    point: self.spots[index].point,
                    facing: 0,
                };
                let mut footprint = ai.footprint(self.technology.advanced_mex?, site);
                // The extractor command can snap a few world units off the deposit.
                footprint.min.x -= 8.0;
                footprint.min.z -= 8.0;
                footprint.max.x += 8.0;
                footprint.max.z += 8.0;
                Some(footprint)
            })
    }

    /// Resume a partial T2 extractor, upgrade a T1 extractor in place,
    /// or install T2 directly if the original deposit has become vacant.
    #[allow(clippy::too_many_arguments)]
    fn upgrade_extractor(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        index: usize,
        tolerance: f32,
        frame: i32,
        tracer: &mut Tracer,
    ) -> bool {
        let Some(def) = self.technology.advanced_mex else {
            return false;
        };
        if self
            .retry_spot
            .get(&index)
            .is_some_and(|&until| frame < until)
            || ai.balance(ai.metal) < 0.3 * ai.cost(def, ai.metal)
        {
            return false;
        }
        let point = self.spots[index].point;
        let task = Task::UpgradeMex(index);
        let previous = world
            .team
            .iter()
            .copied()
            .filter(|unit| unit.point.distance(point) <= tolerance && ai.is_extractor(unit.def))
            .min_by(|a, b| {
                b.def
                    .eq(&def)
                    .cmp(&a.def.eq(&def))
                    .then_with(|| a.point.distance(point).total_cmp(&b.point.distance(point)))
            });
        let reserved = self.reserved_exits();
        let placement = if let Some(unit) = self.resumable(def, point, tolerance) {
            Some(Planned {
                target: Some(unit.id),
                ..Planned::new(task, def, ai.structure_site(unit))
            })
        } else if let Some(unit) = previous {
            self.technology
                .upgrade_site(ai, unit)
                .map(|site| Planned::new(task, def, site))
        } else if self.available_deposit(world, index, frame) {
            let radius = (ai.extractor_radius() * 0.3).clamp(16.0, 24.0);
            ai.site(def, point, radius, 0)
                .filter(|site| site.point.distance(point) <= radius)
                .map(|site| Planned::new(task, def, site))
        } else {
            None
        };
        let placement = placement.filter(|order| {
            let footprint = ai.footprint(def, order.site);
            !reserved.iter().any(|&area| footprint.overlaps(area))
        });
        self.issue_one(ai, builder, placement, frame, None, tracer)
    }

    /// Build the air plant once, queue its initial pair even during
    /// construction and replenish losses once the plant is ready.
    #[allow(clippy::too_many_arguments)]
    fn start_air(
        &mut self,
        ai: &Native,
        world: &World,
        air: &AirModel,
        input: &AirInputs,
        score: f64,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let Some(def) = self.technology.air_factory else {
            return;
        };
        let aircraft = self.technology.air_units;
        if aircraft.iter().all(Option::is_none) {
            return;
        }
        if let Some(plant) = world.team.iter().copied().find(|unit| unit.def == def) {
            for unit in aircraft.into_iter().flatten() {
                if self.air_batch.contains(&(plant.id, unit)) {
                    continue;
                }
                if ai.has_production(plant.id, unit)
                    || self.request_production(ai, plant, unit, frame, "air_batch", tracer)
                {
                    self.air_batch.insert((plant.id, unit));
                    if !self.air_started {
                        self.air_started = true;
                        log_msg(
                            ai,
                            tracer,
                            frame,
                            &format!(
                                "air transition started score={score:.2} upgraded={}/{} starting_t2_ready={}",
                                input.completed_t2_mexes,
                                input.initial_deposit_count,
                                input.starting_t2_ready,
                            ),
                        );
                        if tracer.enabled() {
                            let decision_id = tracer.next_decision_id();
                            tracer.decision(
                                frame,
                                DecisionRecord {
                                    decision_id,
                                    category: "air",
                                    actor_id: Some(plant.id),
                                    actor_key: Some(tracer.unit_key(plant.id)),
                                    pos: Some([plant.point.x, plant.point.z]),
                                    outcome: "accepted",
                                    summary: format!(
                                        "air program started (score={score:.2}, mex={}/{})",
                                        input.completed_t2_mexes, input.initial_deposit_count
                                    ),
                                    cascade: vec![BranchStep {
                                        name: "air_milestones",
                                        status: "accepted",
                                        reason: format!(
                                            "t2_ready={} upgraded={}/{}",
                                            input.starting_t2_ready,
                                            input.completed_t2_mexes,
                                            input.initial_deposit_count
                                        ),
                                    }],
                                    perceptrons: vec![PerceptronEval {
                                        model: "air",
                                        feature_names: AIR_FEATURE_NAMES.to_vec(),
                                        candidates: vec![PerceptronCandidate {
                                            label: "start_air".into(),
                                            threshold: Some(0.0),
                                            accepted: true,
                                            note: Some(format!("score={score:.3}")),
                                            trace: air.trace(input),
                                        }],
                                    }],
                                    vetoes: Vec::new(),
                                    test_fixture: Some(json!({
                                        "kind": "air",
                                        "starting_t2_ready": input.starting_t2_ready,
                                        "initial_deposit_count": input.initial_deposit_count,
                                        "completed_t2_mexes": input.completed_t2_mexes,
                                        "metal_surplus": input.metal_surplus,
                                        "energy_surplus": input.energy_surplus,
                                    })),
                                },
                            );
                        }
                    }
                }
            }
            let limit = (world.economy.force_limit(6) / 2).clamp(3, 10);
            self.reinforce(ai, world, plant, Line::air(aircraft), limit, frame, tracer);
            return;
        }
        if self.work.values().any(|work| work.task == Task::AirFactory)
            || ai.balance(ai.metal) < 0.40 * ai.cost(def, ai.metal)
        {
            return;
        }
        let builder = [
            world
                .team
                .iter()
                .copied()
                .find(|&u| u.def == self.kit.constructor && self.available(ai, u)),
            world.unit(self.commander),
            self.technology
                .advanced_constructor
                .and_then(|id| world.ready(id)),
        ]
        .into_iter()
        .flatten()
        .find(|&unit| self.available(ai, unit) && ai.build_options(unit.def).contains(&def));
        if let Some(builder) = builder {
            let plan = self.plan_factory(
                ai,
                world,
                builder,
                def,
                Task::AirFactory,
                &self.reserved_exits(),
            );
            let decision_id = tracer.enabled().then(|| tracer.next_decision_id());
            if self.issue_one(ai, builder, plan, frame, decision_id, tracer) {
                log_msg(
                    ai,
                    tracer,
                    frame,
                    &format!(
                        "air transition site ordered score={score:.2} upgraded={}/{} starting_t2_ready={}",
                        input.completed_t2_mexes,
                        input.initial_deposit_count,
                        input.starting_t2_ready,
                    ),
                );
                if let Some(decision_id) = decision_id {
                    tracer.decision(
                        frame,
                        DecisionRecord {
                            decision_id,
                            category: "air",
                            actor_id: Some(builder.id),
                            actor_key: Some(tracer.unit_key(builder.id)),
                            pos: Some([builder.point.x, builder.point.z]),
                            outcome: "accepted",
                            summary: format!(
                                "ordered air factory {} (score={score:.2})",
                                ai.name(def)
                            ),
                            cascade: vec![BranchStep {
                                name: "air_milestones",
                                status: "accepted",
                                reason: format!(
                                    "t2_ready={} upgraded={}/{}",
                                    input.starting_t2_ready,
                                    input.completed_t2_mexes,
                                    input.initial_deposit_count
                                ),
                            }],
                            perceptrons: vec![PerceptronEval {
                                model: "air",
                                feature_names: AIR_FEATURE_NAMES.to_vec(),
                                candidates: vec![PerceptronCandidate {
                                    label: "start_air".into(),
                                    threshold: Some(0.0),
                                    accepted: true,
                                    note: Some(format!("score={score:.3}")),
                                    trace: air.trace(input),
                                }],
                            }],
                            vetoes: Vec::new(),
                            test_fixture: Some(json!({
                                "kind": "air",
                                "starting_t2_ready": input.starting_t2_ready,
                                "initial_deposit_count": input.initial_deposit_count,
                                "completed_t2_mexes": input.completed_t2_mexes,
                                "metal_surplus": input.metal_surplus,
                                "energy_surplus": input.energy_surplus,
                            })),
                        },
                    );
                }
            }
        }
    }
}
