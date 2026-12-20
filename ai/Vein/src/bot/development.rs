//! Assign free workers without double-booking sites, templates or technology.

use super::{
    DefenseModels, FactoryKind, Native, Planned, PlanningArea, Point, SITE_RETRY_FRAMES,
    STRONG_AVERAGE_WIND, Strategy, Survey, Task, Unit, World, log_msg, strategy,
};
use crate::defense::DefenseTrace;
use crate::trace::{BranchStep, DecisionRecord, Tracer};

/// An exposed builder may be closer to the enemy than to the factory.
/// Bias replacement power behind the base during a raid. The usual site
/// finder still checks footprints, cooldowns and open exit lanes.
fn power_center(home: Point, builder: Point, enemies: &[Point]) -> Point {
    let Some(&nearest) = enemies
        .iter()
        .min_by(|a, b| a.distance(home).total_cmp(&b.distance(home)))
    else {
        return builder;
    };
    let distance = nearest.distance(home);
    if !(1.0..850.0).contains(&distance) {
        return builder;
    }
    let scale = 272.0 / distance;
    Point {
        x: home.x + (home.x - nearest.x) * scale,
        z: home.z + (home.z - nearest.z) * scale,
    }
}

impl Survey {
    /// Dispatch every available constructor once. The first free worker
    /// gets first refusal on new technology or defense. Later workers see
    /// those reservations immediately, including travel to an unbuilt site.
    pub(super) fn assign_builders(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        model: &DefenseModels,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let constructor = self.kit.constructor;
        let pressure = self.home_under_pressure(world);
        self.expire_idle_defense(frame);
        if pressure {
            self.secure_home(ai, world, model, frame, tracer);
        }
        for &builder in world
            .team
            .iter()
            .filter(|u| u.def == constructor && u.ready)
        {
            if self.available(ai, builder) {
                self.assign_constructor(ai, world, strategy, model, builder, frame, tracer);
            }
        }
        if let Some(commander) = world
            .unit(self.commander)
            .filter(|&u| self.available(ai, u))
        {
            let decision_id = tracer.enabled().then(|| tracer.next_decision_id());
            let mut cascade = Vec::new();
            let mut outcome = "rejected";
            let summary;
            if self.recover_metal(ai, world, commander, frame, decision_id, tracer) {
                cascade.push(BranchStep {
                    name: "recover_metal",
                    status: "accepted",
                    reason: "reclaiming nearby metal".into(),
                });
                outcome = "accepted";
                summary = "commander: recover_metal".into();
            } else {
                cascade.push(BranchStep {
                    name: "recover_metal",
                    status: "rejected",
                    reason: if world.economy.metal >= 240.0 {
                        "metal >= 240".into()
                    } else {
                        "no safe reclaimable feature".into()
                    },
                });
                if self.assist_tech(ai, world, commander)
                    || self.assist_project(ai, world, commander)
                {
                    cascade.push(BranchStep {
                        name: "assist_project",
                        status: "accepted",
                        reason: "assisting nearby major project".into(),
                    });
                    outcome = "accepted";
                    summary = "commander: assist_project".into();
                } else {
                    cascade.push(BranchStep {
                        name: "assist_project",
                        status: "rejected",
                        reason: "no assistable project or low funds".into(),
                    });
                    let developed = self.develop(
                        ai,
                        world,
                        strategy,
                        commander,
                        frame,
                        true,
                        decision_id,
                        tracer,
                    );
                    cascade.push(BranchStep {
                        name: "develop",
                        status: if developed { "accepted" } else { "rejected" },
                        reason: if developed {
                            "queued power or expansion".into()
                        } else {
                            "no affordable power or reachable deposit".into()
                        },
                    });
                    if developed {
                        outcome = "accepted";
                        summary = "commander: develop".into();
                    } else {
                        summary = "commander: idle (no valid build)".into();
                    }
                }
            }
            if let Some(decision_id) = decision_id {
                tracer.decision(
                    frame,
                    DecisionRecord {
                        decision_id,
                        category: "commander",
                        actor_id: Some(commander.id),
                        actor_key: Some(tracer.unit_key(commander.id)),
                        pos: Some([commander.point.x, commander.point.z]),
                        outcome,
                        summary,
                        cascade,
                        perceptrons: Vec::new(),
                        vetoes: Vec::new(),
                        test_fixture: None,
                    },
                );
            }
        }
    }

    /// A close start can threaten the factory before enemy units enter
    /// sight. Air starts also need time to respond to intercepted workers.
    fn home_under_pressure(&self, world: &World) -> bool {
        self.close_start()
            || !world.safe(self.base, 450.0)
            || (self.kit.kind == FactoryKind::Air && world.enemy_air.is_some())
    }

    /// The first accepted order wins. Recover production and stalled power
    /// first, then defend against a raid or finish a pending layout, then tech.
    /// In a lull, invest in factory support, then defense and conversion.
    /// Expansion or additional power gets the remaining time.
    #[allow(clippy::too_many_arguments)]
    fn assign_constructor(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        model: &DefenseModels,
        builder: Unit,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        let decision_id = tracer.enabled().then(|| tracer.next_decision_id());
        let mut cascade = Vec::new();
        let mut defense_trace: Option<DefenseTrace> = None;
        let finish = |tracer: &mut Tracer,
                      category: &'static str,
                      outcome: &'static str,
                      summary: String,
                      cascade: Vec<BranchStep>,
                      defense_trace: Option<DefenseTrace>| {
            if let Some(decision_id) = decision_id {
                let (perceptrons, vetoes, test_fixture) = defense_trace
                    .map(|t| (t.perceptrons, t.vetoes, t.test_fixture))
                    .unwrap_or_default();
                tracer.decision(
                    frame,
                    DecisionRecord {
                        decision_id,
                        category,
                        actor_id: Some(builder.id),
                        actor_key: Some(tracer.unit_key(builder.id)),
                        pos: Some([builder.point.x, builder.point.z]),
                        outcome,
                        summary,
                        cascade,
                        perceptrons,
                        vetoes,
                        test_fixture,
                    },
                );
            }
        };

        if self.resume_plant(ai, world, builder, frame, decision_id, tracer) {
            cascade.push(BranchStep {
                name: "resume_plant",
                status: "accepted",
                reason: "resuming interrupted factory".into(),
            });
            finish(
                tracer,
                "constructor",
                "accepted",
                format!("builder {}: resume_plant", builder.id),
                cascade,
                None,
            );
            return;
        }
        cascade.push(BranchStep {
            name: "resume_plant",
            status: "rejected",
            reason: if self.abandoned.is_empty() {
                "no abandoned foundations".into()
            } else {
                "no safe resumable plant".into()
            },
        });

        if world.economy.low_power()
            && self.add_power(ai, world, builder, frame, decision_id, tracer)
        {
            cascade.push(BranchStep {
                name: "low_power_power",
                status: "accepted",
                reason: "low power emergency generator".into(),
            });
            finish(
                tracer,
                "constructor",
                "accepted",
                format!("builder {}: low_power_power", builder.id),
                cascade,
                None,
            );
            return;
        }
        cascade.push(BranchStep {
            name: "low_power_power",
            status: if world.economy.low_power() {
                "rejected"
            } else {
                "skipped"
            },
            reason: if world.economy.low_power() {
                "power task already active or no site".into()
            } else {
                "energy above low_power threshold".into()
            },
        });

        if self.recover_metal(ai, world, builder, frame, decision_id, tracer) {
            cascade.push(BranchStep {
                name: "recover_metal",
                status: "accepted",
                reason: "reclaiming nearby metal".into(),
            });
            finish(
                tracer,
                "constructor",
                "accepted",
                format!("builder {}: recover_metal", builder.id),
                cascade,
                None,
            );
            return;
        }
        cascade.push(BranchStep {
            name: "recover_metal",
            status: "rejected",
            reason: if world.economy.metal >= 240.0 {
                "metal >= 240".into()
            } else {
                "no safe reclaimable feature".into()
            },
        });

        let prioritize_defense =
            self.home_under_pressure(world) || !self.defense_pending.is_empty();
        if prioritize_defense {
            let (accepted, dt) =
                self.defend_traced(ai, world, model, builder, frame, decision_id, tracer);
            if dt.is_some() {
                defense_trace = dt;
            }
            if accepted {
                cascade.push(BranchStep {
                    name: "defend",
                    status: "accepted",
                    reason: "priority defense order issued".into(),
                });
                finish(
                    tracer,
                    "defense",
                    "accepted",
                    format!("builder {}: priority defend", builder.id),
                    cascade,
                    defense_trace,
                );
                return;
            }
            cascade.push(BranchStep {
                name: "defend",
                status: "rejected",
                reason: defense_reject_reason(self, frame, defense_trace.as_ref()),
            });
        }

        if self.assist_tech(ai, world, builder) {
            cascade.push(BranchStep {
                name: "assist_tech",
                status: "accepted",
                reason: "hurrying the T2 plant or an advanced constructor".into(),
            });
            finish(
                tracer,
                "tech",
                "accepted",
                format!("builder {}: assist_tech", builder.id),
                cascade,
                defense_trace,
            );
            return;
        }
        if self.start_primary_t2(ai, world, builder, frame, decision_id, tracer) {
            cascade.push(BranchStep {
                name: "start_primary_t2",
                status: "accepted",
                reason: "started T2 factory".into(),
            });
            finish(
                tracer,
                "tech",
                "accepted",
                format!("builder {}: start_primary_t2", builder.id),
                cascade,
                defense_trace,
            );
            return;
        }
        cascade.push(BranchStep {
            name: "start_primary_t2",
            status: "rejected",
            reason: if self.tech_approved {
                "T2 exists, unaffordable, or no site".into()
            } else {
                format!("tech score {:.2} < 0", self.tech_score)
            },
        });

        if prioritize_defense {
            cascade.push(BranchStep {
                name: "add_tower",
                status: "skipped",
                reason: "home under pressure".into(),
            });
        } else if self.add_tower(ai, world, builder, frame, decision_id, tracer) {
            cascade.push(BranchStep {
                name: "add_tower",
                status: "accepted",
                reason: "added construction turret".into(),
            });
            finish(
                tracer,
                "constructor",
                "accepted",
                format!("builder {}: add_tower", builder.id),
                cascade,
                None,
            );
            return;
        } else {
            cascade.push(BranchStep {
                name: "add_tower",
                status: "rejected",
                reason: format!(
                    "tower_limit={} active_support={}",
                    world.economy.tower_limit(),
                    self.work.values().any(|w| w.task == Task::FactorySupport)
                ),
            });
        }

        if self.repair_base(ai, world, builder) {
            cascade.push(BranchStep {
                name: "repair_base",
                status: "accepted",
                reason: "repairing damaged structure".into(),
            });
            finish(
                tracer,
                "constructor",
                "accepted",
                format!("builder {}: repair_base", builder.id),
                cascade,
                defense_trace,
            );
            return;
        }
        cascade.push(BranchStep {
            name: "repair_base",
            status: "rejected",
            reason: "no damaged structure in build reach".into(),
        });

        if self.assist_project(ai, world, builder) {
            cascade.push(BranchStep {
                name: "assist_project",
                status: "accepted",
                reason: "assisting major project".into(),
            });
            finish(
                tracer,
                "constructor",
                "accepted",
                format!("builder {}: assist_project", builder.id),
                cascade,
                defense_trace,
            );
            return;
        }
        cascade.push(BranchStep {
            name: "assist_project",
            status: "rejected",
            reason: "metal < 270, low_power, or no nearby project".into(),
        });

        if !prioritize_defense {
            let (accepted, dt) =
                self.defend_traced(ai, world, model, builder, frame, decision_id, tracer);
            if dt.is_some() {
                defense_trace = dt;
            }
            if accepted {
                cascade.push(BranchStep {
                    name: "defend",
                    status: "accepted",
                    reason: "defense order issued".into(),
                });
                finish(
                    tracer,
                    "defense",
                    "accepted",
                    format!("builder {}: defend", builder.id),
                    cascade,
                    defense_trace,
                );
                return;
            }
            cascade.push(BranchStep {
                name: "defend",
                status: "rejected",
                reason: defense_reject_reason(self, frame, defense_trace.as_ref()),
            });

            if self.add_converter(ai, world, builder, frame, decision_id, tracer) {
                cascade.push(BranchStep {
                    name: "add_converter",
                    status: "accepted",
                    reason: "added energy converter".into(),
                });
                finish(
                    tracer,
                    "constructor",
                    "accepted",
                    format!("builder {}: add_converter", builder.id),
                    cascade,
                    defense_trace,
                );
                return;
            }
            cascade.push(BranchStep {
                name: "add_converter",
                status: "rejected",
                reason: format!("converter_limit={}", world.economy.converter_limit()),
            });
        }

        let developed = self.develop(
            ai,
            world,
            strategy,
            builder,
            frame,
            false,
            decision_id,
            tracer,
        );
        cascade.push(BranchStep {
            name: "develop",
            status: if developed { "accepted" } else { "rejected" },
            reason: if developed {
                "queued power or expansion".into()
            } else {
                "no needed power or reachable safe deposit".into()
            },
        });
        let category = if defense_trace.is_some() {
            "defense"
        } else {
            "constructor"
        };
        finish(
            tracer,
            category,
            if developed { "accepted" } else { "rejected" },
            if developed {
                format!("builder {}: develop", builder.id)
            } else {
                format!("builder {}: idle (all branches rejected)", builder.id)
            },
            cascade,
            defense_trace,
        );
    }

    /// Release remaining reservations if nobody can take the next slot.
    /// A build already underway may take longer than the idle deadline.
    fn expire_idle_defense(&mut self, frame: i32) {
        if self.defense_pending.is_empty()
            || self.work.values().any(|work| work.task == Task::Defense)
        {
            self.defense_idle_since = None;
        } else {
            let since = *self.defense_idle_since.get_or_insert(frame);
            if frame - since >= 30 * 30 {
                self.defense_pending.clear();
                self.defense_idle_since = None;
            }
        }
    }

    /// Choose a layout when needed and submit one affordable, valid slot.
    /// The rest stay reserved until completion or an interruption.
    #[allow(clippy::too_many_arguments)]
    pub(super) fn defend(
        &mut self,
        ai: &Native,
        world: &World,
        model: &DefenseModels,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let (accepted, trace) =
            self.defend_traced(ai, world, model, builder, frame, decision_id, tracer);
        if let Some(trace) = trace {
            if tracer.enabled() && decision_id.is_none() {
                let id = tracer.next_decision_id();
                tracer.decision(
                    frame,
                    DecisionRecord {
                        decision_id: id,
                        category: "defense",
                        actor_id: Some(builder.id),
                        actor_key: Some(tracer.unit_key(builder.id)),
                        pos: Some([builder.point.x, builder.point.z]),
                        outcome: if accepted { "accepted" } else { "rejected" },
                        summary: format!(
                            "secure_home defense: {}",
                            if accepted { "ordered" } else { "rejected" }
                        ),
                        cascade: vec![BranchStep {
                            name: "secure_home",
                            status: if accepted { "accepted" } else { "rejected" },
                            reason: defense_reject_reason(self, frame, Some(&trace)),
                        }],
                        perceptrons: trace.perceptrons,
                        vetoes: trace.vetoes,
                        test_fixture: trace.test_fixture,
                    },
                );
            }
        }
        accepted
    }

    #[allow(clippy::too_many_arguments)]
    fn defend_traced(
        &mut self,
        ai: &Native,
        world: &World,
        model: &DefenseModels,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> (bool, Option<DefenseTrace>) {
        // A template is one ordered work list. Keep its unbuilt slots
        // reserved and finish the current slot before dispatching the next.
        if self.work.values().any(|work| work.task == Task::Defense) {
            return (false, None);
        }
        let mut captured_trace = None;
        if self.defense_pending.is_empty() {
            if frame < self.next_defense {
                return (false, None);
            }
            self.next_defense = frame + 180;
            let mut reserved = self.reserved_ground();
            reserved.extend(self.initial_upgrade_space(ai));
            let area = PlanningArea {
                navigation: self.builder_routes.at(
                    ai,
                    self.terrain.as_ref(),
                    builder.def,
                    builder.point,
                ),
                home: self.base,
                surface_target: self.kit.factory,
                air_target: world.enemy_air,
                economy: world.economy,
                hostiles: &world.hostiles,
                team: &world.team,
                visible: &world.visible,
                terrain: self.terrain.as_ref(),
                kind: self.kit.kind,
                clusters: &self.clusters,
                passages: &self.passages,
                strongpoints: &self.strongpoints,
                deposits: &self.spots,
                reserved: &reserved,
                blocked: &self.retry_sites,
            };
            let (plan, trace) = crate::defense::plan_traced(
                ai,
                model,
                &self.prefix,
                builder,
                area,
                tracer.enabled(),
            );
            if tracer.enabled() {
                if !trace.site_snapshots.is_empty() {
                    self.last_defense_sites = trace.site_snapshots.clone();
                }
                captured_trace = Some(trace);
            }
            let Some(plan) = plan else {
                return (false, captured_trace);
            };
            log_msg(
                ai,
                tracer,
                frame,
                &format!(
                    "defense plan template={} area=({:.0},{:.0}) copies={} slots={} cost={:.0} budget={:.0}",
                    plan.template,
                    plan.area.x,
                    plan.area.z,
                    plan.layouts,
                    plan.orders.len(),
                    plan.cost,
                    plan.budget,
                ),
            );
            self.defense_pending.extend(plan.orders);
        }
        let Some(&next) = self.defense_pending.front() else {
            return (false, captured_trace);
        };
        // A different builder may finish the next slot. Leave the order
        // reserved if this builder lacks the definition or cannot reach it.
        if !ai.build_options(builder.def).contains(&next.def) {
            return (false, captured_trace);
        }
        let navigation =
            self.builder_routes
                .at(ai, self.terrain.as_ref(), builder.def, builder.point);
        if navigation
            .approach(next.site.point, ai.build_distance(builder.def))
            .is_none()
        {
            return (false, captured_trace);
        }
        self.defense_pending.pop_front();
        if ai.can_place(next.def, next.site)
            && self.issue_one(
                ai,
                builder,
                Some(Planned::new(Task::Defense, next.def, next.site)),
                frame,
                decision_id,
                tracer,
            )
        {
            return (true, captured_trace);
        }
        self.defense_pending.clear();
        self.retry_sites
            .push((next.def, next.site.point, frame + SITE_RETRY_FRAMES));
        (false, captured_trace)
    }

    /// Build one generator at a time. A solar collector has no energy
    /// construction cost, which lets a stalled base restart even in a lull.
    fn add_power(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        if self.work.values().any(|w| w.task == Task::Energy) {
            return false;
        }
        let power = if self.kit.kind == FactoryKind::Water {
            self.kit.tide
        } else if ai.average_wind() > STRONG_AVERAGE_WIND
            && (!world.economy.low_power()
                || (world.count(self.kit.solar) >= 2 && world.economy.energy > 60.0))
        {
            // On windy maps, retain a small guaranteed base load before
            // favoring the cheaper wind turbines during brief dips.
            self.kit.wind.or(Some(self.kit.solar))
        } else {
            Some(self.kit.solar)
        };
        let Some(def) = power else { return false };
        if !world.economy.low_power() && world.economy.metal < 0.65 * ai.cost(def, ai.metal) {
            return false;
        }
        let from = power_center(self.base, builder.point, &world.sightings);
        let plan = self.plan_near(ai, def, Task::Energy, from, &self.reserved_ground());
        self.issue_one(ai, builder, plan, frame, decision_id, tracer)
    }

    /// Workers supply the base. The commander normally secures new metal
    /// fields but can take over if all workers are busy and power runs low.
    #[allow(clippy::too_many_arguments)]
    fn develop(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        builder: Unit,
        frame: i32,
        commander: bool,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let advanced = self.kit.tech.is_some_and(|id| world.count(id) > 0)
            || self.work.values().any(|work| work.task == Task::Tech);
        if (!commander || world.economy.low_power() || advanced)
            && world.economy.needs_power(advanced)
            && self.add_power(ai, world, builder, frame, decision_id, tracer)
        {
            return true;
        }
        self.expand(
            ai,
            world,
            builder,
            strategy.expansion_range,
            frame,
            commander,
            decision_id,
            tracer,
        )
    }

    /// Rank unclaimed sites from the builder's position. Constructors take
    /// one site. The commander can queue the rest of the same cluster.
    #[allow(clippy::too_many_arguments)]
    fn expand(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        range: f32,
        frame: i32,
        commander: bool,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let mut targets = Vec::new();
        for (cluster_index, cluster) in self.clusters.iter().enumerate() {
            // Every member lies within one cluster diameter of its center.
            // Skip distant groups before testing individual deposits.
            if builder.point.distance(cluster.center) > range + cluster.width {
                continue;
            }
            let cluster_value =
                strategy::cluster_priority(cluster, builder.point, &world.hostiles, commander);
            for &index in &cluster.deposits {
                let spot = self.spots[index];
                let distance = builder.point.distance(spot.point);
                if distance > range || !self.available_deposit(world, index, frame) {
                    continue;
                }
                if self.kit.kind == FactoryKind::Water && ai.elevation(spot.point) > -15.0 {
                    continue;
                }
                if commander && !self.commander_can_expand(world, spot.point, frame) {
                    continue;
                }
                let sighted_range = strategy::hostile_distance(spot.point, &world.sightings);
                if sighted_range < if commander { 320.0 } else { 440.0 }
                    || (!commander && !world.safe(spot.point, 200.0))
                {
                    continue;
                }
                let expected_range = strategy::hostile_distance(spot.point, &self.expected);
                let risk = 1.0 - (expected_range.min(sighted_range) / 2_400.0).min(1.0);
                let safety = if commander {
                    1.0 + 0.35 * risk
                } else {
                    1.0 - 0.5 * risk
                };
                let score = cluster_value * spot.income * safety / (1.0 + distance / 520.0);
                targets.push((cluster_index, index, score));
            }
        }
        targets.sort_by(|a, b| b.2.total_cmp(&a.2));
        let reach = ai.build_distance(builder.def);
        let navigation =
            self.builder_routes
                .at(ai, self.terrain.as_ref(), builder.def, builder.point);
        // Retain the best six reachable alternatives in place. The
        // commander may also append other sites from the chosen cluster.
        let mut found = 0;
        targets.retain(|&(_, index, _)| {
            if !commander && found == 6 {
                return false;
            }
            let reachable = navigation
                .approach(self.spots[index].point, reach)
                .is_some();
            found += usize::from(reachable);
            reachable
        });
        let mut reserved = self.reserved_ground();
        for &(cluster, index, _) in targets.iter().take(6) {
            let Some(order) = self.plan_mex(ai, index, Task::Expansion(index), &reserved) else {
                self.retry_spot.insert(index, frame + 900);
                continue;
            };
            if !commander {
                if self.issue_one(ai, builder, Some(order), frame, decision_id, tracer) {
                    return true;
                }
                continue;
            }
            let mut plan = vec![order];
            reserved.push(ai.footprint(order.def, order.site));
            for &(_, next, _) in targets
                .iter()
                .filter(|&&(group, spot, _)| group == cluster && spot != index)
            {
                if let Some(order) = self.plan_mex(ai, next, Task::Expansion(next), &reserved) {
                    reserved.push(ai.footprint(order.def, order.site));
                    plan.push(order);
                }
            }
            return self.issue_commander_plan(ai, builder, &plan, frame, decision_id, tracer) > 0;
        }
        false
    }
}

fn defense_reject_reason(survey: &Survey, frame: i32, trace: Option<&DefenseTrace>) -> String {
    if survey.work.values().any(|w| w.task == Task::Defense) {
        return "defense build already active".into();
    }
    if let Some(trace) = trace {
        if !trace.vetoes.is_empty() {
            return trace.vetoes[0].clone();
        }
        if let Some(worth) = trace
            .perceptrons
            .iter()
            .find(|p| p.model == "defense.worth")
        {
            if worth.candidates.iter().all(|c| !c.accepted) {
                return "all candidate sites below worth_threshold".into();
            }
        }
    }
    if frame < survey.next_defense {
        return format!("defense cooldown ({}f left)", survey.next_defense - frame);
    }
    "no valid reachable defense slot".into()
}

#[cfg(test)]
mod tests {
    use super::power_center;
    use crate::strategy::Point;

    #[test]
    fn power_moves_away_from_the_nearest_raider_only_during_contact() {
        let home = Point {
            x: 1000.0,
            z: 1000.0,
        };
        let worker = Point {
            x: 1100.0,
            z: 1040.0,
        };
        let far = Point { x: 50.0, z: 1000.0 };
        let raid = Point {
            x: 1300.0,
            z: 1000.0,
        };
        assert_eq!(power_center(home, worker, &[]), worker);
        assert_eq!(power_center(home, worker, &[far]), worker);
        let protected = power_center(home, worker, &[far, raid]);
        assert!(protected.distance(raid) > home.distance(raid));
        assert_eq!(protected.distance(home), 272.0);
    }
}
