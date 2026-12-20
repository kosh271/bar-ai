//! Reconcile engine events with orders, reserve space and submit construction.

use super::{
    DefId, FactorySearch, Native, Opening, Planned, Point, Rect, SITE_RETRY_FRAMES, SITE_TOLERANCE,
    Site, Survey, Task, Unit, Work, WorkStatus, World, log_msg, placement,
};
use crate::bot::opening::optimize_route;
use crate::trace::{OrderRecord, Tracer};

struct PendingWorkEvent {
    event: &'static str,
    task: String,
    builder_id: super::UnitId,
    target_unit: Option<super::UnitId>,
    def_name: String,
    pos: Point,
    reason: Option<&'static str>,
    elapsed: i32,
    decision_id: Option<u64>,
}

impl Survey {
    /// Advance the work ledger against a single engine snapshot. A callback
    /// identifies a candidate unit. The next snapshot confirms construction,
    /// completion or loss. Only the head of the commander queue times out.
    pub(super) fn reconcile(
        &mut self,
        ai: &Native,
        world: &World,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        self.abandoned
            .retain(|&id, _| world.unit(id).is_some_and(|unit| !unit.ready));
        self.salvage_until.retain(|_, until| frame < *until);
        self.rest_until.retain(|_, until| frame < *until);
        self.retry_sites.retain(|&(_, _, until)| frame < until);
        for work in &mut self.commander_queue {
            work.resolve_target(world, frame);
        }
        let mut commander_interrupted = false;
        let mut work_events: Vec<PendingWorkEvent> = Vec::new();
        let mut log_lines: Vec<String> = Vec::new();
        self.work.retain(|&builder, work| {
            if let Some(unit) = work.resolve_target(world, frame) {
                log_lines.push(format!(
                    "started {:?} builder={builder} unit={unit}",
                    work.task
                ));
                work_events.push(PendingWorkEvent {
                    event: "started",
                    task: format!("{:?}", work.task),
                    builder_id: builder,
                    target_unit: Some(unit),
                    def_name: ai.name(work.def),
                    pos: work.point,
                    reason: None,
                    elapsed: frame - work.issued,
                    decision_id: work.decision_id,
                });
            }
            let actor = world.unit(builder).map(|unit| (unit, ai.idle(unit)));
            let target = work.target.and_then(|id| world.unit(id)).map(|unit| {
                (
                    unit,
                    if unit.ready {
                        1.0
                    } else {
                        ai.build_progress(unit.id)
                    },
                )
            });
            let status = work.status(frame, actor, target);
            let skipped = builder == self.commander
                && status == WorkStatus::Active
                && self
                    .commander_queue
                    .iter()
                    .any(|queued| queued.target.is_some())
                && !ai.has_construction(builder, work.def, work.point, work.target);
            match if skipped {
                WorkStatus::Interrupted("queued site skipped")
            } else {
                status
            } {
                WorkStatus::Active => true,
                WorkStatus::Complete(unit) => {
                    self.opening.completed(work.task);
                    if let Some(exit) = work.exit {
                        ai.set_rally(unit, exit.rally);
                        self.factory_exits.insert(unit, exit);
                    }
                    log_lines.push(format!(
                        "completed {:?} builder={builder} unit={unit}",
                        work.task
                    ));
                    work_events.push(PendingWorkEvent {
                        event: "completed",
                        task: format!("{:?}", work.task),
                        builder_id: builder,
                        target_unit: Some(unit),
                        def_name: ai.name(work.def),
                        pos: work.point,
                        reason: None,
                        elapsed: frame - work.issued,
                        decision_id: work.decision_id,
                    });
                    false
                }
                WorkStatus::Interrupted(reason) => {
                    if work.task == Task::Defense {
                        self.defense_pending.clear();
                    }
                    commander_interrupted |= builder == self.commander;
                    if !work.lost_builder && actor.is_some_and(|(_, idle)| !idle) {
                        ai.cancel_construction(builder, work.def, work.point, work.target);
                    }
                    if let Some((unit, _)) =
                        target.filter(|(unit, _)| !work.lost_target && !unit.ready)
                    {
                        self.abandoned.insert(unit.id, unit);
                    }
                    if matches!(reason, "movement failed" | "travel stalled") {
                        self.rest_until.insert(builder, frame + 15 * 30);
                    }
                    if work.task == Task::Factory && reason == "construction lost" {
                        self.next_restoration = frame + 15 * 30;
                    }
                    // A replacement builder can rescue an abandoned factory
                    // quickly. Failed empty sites keep the full retry delay.
                    let partial_plant =
                        work.exit.is_some() && target.is_some() && !work.lost_target;
                    let retry_frame = frame
                        + if partial_plant {
                            5 * 30
                        } else {
                            SITE_RETRY_FRAMES
                        };
                    self.retry_sites.push((work.def, work.point, retry_frame));
                    if let Some(index) = work.task.deposit() {
                        self.retry_spot.insert(index, retry_frame);
                        if matches!(work.task, Task::Mex(_)) {
                            self.blocked_in_opening.insert(index);
                        }
                    }
                    if matches!(
                        work.task,
                        Task::PowerWind | Task::PowerSolar | Task::PowerTidal
                    ) {
                        self.opening.completed(work.task);
                    }
                    log_lines.push(format!(
                        "interrupted {:?} builder={builder} reason={reason}",
                        work.task
                    ));
                    work_events.push(PendingWorkEvent {
                        event: "interrupted",
                        task: format!("{:?}", work.task),
                        builder_id: builder,
                        target_unit: work.target,
                        def_name: ai.name(work.def),
                        pos: work.point,
                        reason: Some(reason),
                        elapsed: frame - work.issued,
                        decision_id: work.decision_id,
                    });
                    false
                }
            }
        });
        for line in log_lines {
            log_msg(ai, tracer, frame, &line);
        }
        for ev in work_events {
            tracer.work_event(
                frame,
                ev.event,
                &ev.task,
                ev.builder_id,
                ev.target_unit,
                ev.def_name,
                ev.pos,
                ev.reason,
                ev.elapsed,
                ev.decision_id,
            );
        }
        if self.opening == Opening::PlanPower {
            self.opening = self.power_opening(ai);
        }
        if commander_interrupted {
            let mut owned_tail = false;
            for work in self.commander_queue.drain(..) {
                if let Some(unit) = work.target.and_then(|id| world.unit(id)) {
                    if !unit.ready {
                        self.abandoned.insert(unit.id, unit);
                    } else {
                        self.opening.completed(work.task);
                        if let Some(exit) = work.exit {
                            ai.set_rally(unit.id, exit.rally);
                            self.factory_exits.insert(unit.id, exit);
                        }
                    }
                }
                owned_tail |=
                    ai.has_construction(self.commander, work.def, work.point, work.target);
            }
            if owned_tail {
                ai.stop(self.commander);
            }
        } else if !self.work.contains_key(&self.commander) {
            if let Some((mut next, commander)) = self
                .commander_queue
                .pop_front()
                .zip(world.unit(self.commander))
            {
                next.activate(commander.point, frame);
                self.work.insert(self.commander, next);
            }
        }
    }

    /// Exclude allied extractors, recent failures and every pending order.
    /// A reserved site stays unavailable even while its builder is walking.
    pub(super) fn available_deposit(&self, world: &World, index: usize, frame: i32) -> bool {
        !world.occupied[index]
            && self
                .retry_spot
                .get(&index)
                .is_none_or(|&until| frame >= until)
            && !self
                .work
                .values()
                .chain(&self.commander_queue)
                .any(|work| work.task.deposit() == Some(index))
    }

    /// Collect rectangles that new orders must leave clear: queued
    /// footprints, future defense slots, factory doorways and shared lanes.
    pub(super) fn reserved_ground(&self) -> Vec<Rect> {
        let mut reserved = self.solid_reservations();
        reserved.extend(self.doorways());
        reserved.extend_from_slice(&self.corridors);
        reserved
    }

    /// Try to finish a surviving foundation first. Otherwise choose a build
    /// site and facing together so the resulting exit stays usable.
    pub(super) fn plan_factory(
        &self,
        ai: &Native,
        world: &World,
        builder: Unit,
        def: DefId,
        task: Task,
        batch: &[Rect],
    ) -> Option<Planned> {
        // `batch` holds footprints of a plan that has not been submitted yet.
        let solid: Vec<_> = self
            .solid_reservations()
            .into_iter()
            .chain(self.initial_upgrade_space(ai))
            .chain(batch.iter().copied())
            .collect();
        let doorways = self.doorways();
        let lanes = self.lanes.get(&def).and_then(Option::as_ref);
        let blockers = ai.blockers(self.base, placement::FACTORY_RANGE + 720.0);
        let enemy = if world.sightings.is_empty() {
            &world.hostiles
        } else {
            &world.sightings
        }
        .iter()
        .copied()
        .min_by(|a, b| a.distance(self.base).total_cmp(&b.distance(self.base)));
        let search = FactorySearch {
            terrain: self.terrain.as_ref(),
            base: self.base,
            builder: builder.point,
            enemy,
            blockers: &blockers,
            solid: &solid,
            doorways: &doorways,
            corridors: &self.corridors,
            lanes,
        };
        let plan = self.factory_in(ai, world, search, def, task);
        if plan.is_some() || search.lanes.is_none() {
            return plan;
        }
        // A factory with only its doorway clear is better than no factory,
        // which is what a base with no open lane would otherwise get.
        let unprotected = FactorySearch {
            lanes: None,
            ..search
        };
        let plan = self.factory_in(ai, world, unprotected, def, task);
        if plan.is_some() {
            ai.log(&format!("no lane out of base for {}", ai.name(def)));
        }
        plan
    }

    /// Resume an abandoned foundation of this type, or find a fresh site.
    fn factory_in(
        &self,
        ai: &Native,
        world: &World,
        search: FactorySearch<'_>,
        def: DefId,
        task: Task,
    ) -> Option<Planned> {
        if let Some(unit) = self.resumable(def, self.base, placement::FACTORY_RANGE) {
            let site = ai.structure_site(unit);
            let footprint = ai.footprint(def, site);
            let movers = ai.factory_movers(def);
            let exit = placement::admit(&search, ai.map_size(), def, site, footprint, &movers);
            if let Some(exit) = exit {
                return Some(Planned {
                    target: Some(unit.id),
                    exit: Some(exit),
                    ..Planned::new(task, def, site)
                });
            }
        }
        let (site, exit) = placement::factory_site(ai, def, search, |site| {
            !self.site_on_cooldown(def, site.point)
                && (self.opening != Opening::Done || world.safe(site.point, 160.0))
        })?;
        Some(Planned {
            exit: Some(exit),
            ..Planned::new(task, def, site)
        })
    }

    /// Find a nearby site without issuing any orders. The extra reservations
    /// belong to earlier items in the caller's still-unsubmitted batch.
    pub(super) fn plan_near(
        &self,
        ai: &Native,
        def: DefId,
        task: Task,
        from: Point,
        reserved: &[Rect],
    ) -> Option<Planned> {
        let upgrade_space: Vec<_> = self.initial_upgrade_space(ai).collect();
        let fits = |site: Site| {
            let footprint = ai.footprint(def, site);
            !self.site_on_cooldown(def, site.point)
                && !reserved
                    .iter()
                    .chain(&upgrade_space)
                    .any(|&area| footprint.overlaps(area))
        };
        if let Some(unit) = self.resumable(def, self.base, 360.0) {
            let site = ai.structure_site(unit);
            if fits(site) {
                return Some(Planned {
                    target: Some(unit.id),
                    ..Planned::new(task, def, site)
                });
            }
        }
        let size = ai.map_size();
        let mut best: Option<(f32, Site)> = None;
        let ideal = if task == Task::FactorySupport || from.distance(self.base) <= 300.0 {
            from
        } else {
            self.base
        };
        // A worker returning from the field often has only one search center.
        let origins = std::iter::once(ideal).chain((ideal != self.base).then_some(self.base));
        for origin in origins {
            for offset in [0.0, 48.0, 96.0, 160.0, 248.0, 336.0] {
                let probes = if offset == 0.0 { 1 } else { 8 };
                for i in 0..probes {
                    let angle = std::f32::consts::TAU * i as f32 / probes as f32;
                    let point = Point {
                        x: origin.x + offset * angle.cos(),
                        z: origin.z + offset * angle.sin(),
                    };
                    if !point.on_map(size) {
                        continue;
                    }
                    if let Some(site) = ai.site(def, point, 48.0, 2).filter(|&site| fits(site)) {
                        let distance =
                            site.point.distance(from) + 0.3 * site.point.distance(self.base);
                        if best.is_none_or(|(old, _)| distance < old) {
                            best = Some((distance, site));
                        }
                    }
                }
            }
        }
        best.map(|(_, site)| Planned::new(task, def, site))
    }

    /// Optimize the route, submit its accepted prefix, and reserve its sites.
    /// Only the first order starts an active progress timer. A rejected tail
    /// will be reconsidered from the actual map on the next planning pass.
    pub(super) fn issue_commander_plan(
        &mut self,
        ai: &Native,
        commander: Unit,
        orders: &[Planned],
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> usize {
        let points: Vec<_> = std::iter::once(commander.point)
            .chain(orders.iter().map(|order| order.site.point))
            .collect();
        let costs = self
            .terrain
            .as_ref()
            .zip(ai.movement_limits(commander.def))
            .filter(|_| orders.len() > 1)
            .map_or_else(
                || {
                    points
                        .iter()
                        .map(|&from| points.iter().map(|&to| from.distance(to)).collect())
                        .collect()
                },
                |(terrain, movement)| terrain.travel_costs(&points, movement),
            );
        let (route, original, optimized) = optimize_route(orders, &costs);
        let mut accepted = 0;
        for order in route.into_iter().map(|index| orders[index]) {
            let Some(work) = self.issue(
                ai,
                commander,
                order,
                frame,
                accepted != 0,
                decision_id,
                tracer,
            ) else {
                break;
            };
            if accepted == 0 {
                self.work.insert(commander.id, work);
            } else {
                self.commander_queue.push_back(work);
            }
            accepted += 1;
        }
        log_msg(
            ai,
            tracer,
            frame,
            &format!(
                "commander queued {accepted}/{} builds estimated_travel={original:.0}->{optimized:.0}",
                orders.len(),
            ),
        );
        accepted
    }

    /// Snap a T1 extractor to its deposit or recover a partial extractor there.
    /// The deposit index is stable for the lifetime of the survey.
    pub(super) fn plan_mex(
        &self,
        ai: &Native,
        index: usize,
        task: Task,
        reserved: &[Rect],
    ) -> Option<Planned> {
        let def = self.kit.mex;
        let point = self.spots[index].point;
        // Snapping to the build grid can shift both axes by eight units.
        // A search radius below the diagonal would reject every such site.
        let radius = (ai.extractor_radius() * 0.3).clamp(16.0, 24.0);
        let fits = |site: &Site| {
            !self.site_on_cooldown(def, site.point)
                && !reserved
                    .iter()
                    .any(|&area| ai.footprint(def, *site).overlaps(area))
        };
        if let Some(unit) = self.resumable(def, point, radius) {
            let site = ai.structure_site(unit);
            if fits(&site) {
                return Some(Planned {
                    target: Some(unit.id),
                    ..Planned::new(task, def, site)
                });
            }
        }
        let site = ai
            .site(def, point, radius, 0)
            .filter(|site| site.point.distance(point) <= radius)
            .filter(fits)?;
        Some(Planned::new(task, def, site))
    }

    /// Submit a build or repair and create tracking state only on acceptance.
    /// The caller puts that state in the live ledger or the commander queue.
    #[allow(clippy::too_many_arguments)]
    fn issue(
        &mut self,
        ai: &Native,
        builder: Unit,
        order: Planned,
        frame: i32,
        append: bool,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> Option<Work> {
        let accepted = if let Some(target) = order.target {
            ai.queue_repair(builder.id, target, append)
        } else {
            ai.queue_build(builder.id, order.def, Some(order.site), append)
        };
        if !accepted {
            return None;
        }
        let mut work = Work::new(
            order.task,
            order.def,
            order.site.point,
            builder.point,
            frame,
        );
        work.exit = order.exit;
        work.footprint = Some(ai.footprint(order.def, order.site));
        work.decision_id = decision_id;
        if let Some(target) = order.target {
            self.abandoned.remove(&target);
            work.target = Some(target);
            work.build_progress = ai.build_progress(target);
        }
        let target_name = ai.name(order.def);
        log_msg(
            ai,
            tracer,
            frame,
            &format!(
                "ordered {:?} {} builder={} at=({:.0},{:.0}) facing={} exit_width={:.0} append={append}",
                order.task,
                target_name,
                builder.id,
                order.site.point.x,
                order.site.point.z,
                order.site.facing,
                order.exit.map_or(0.0, |exit| exit.width),
            ),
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
                    order_type: if order.target.is_some() {
                        "repair"
                    } else {
                        "build"
                    },
                    task: format!("{:?}", order.task),
                    target_def: Some(target_name),
                    target_unit: order.target,
                    pos: Some([order.site.point.x, order.site.point.z]),
                    facing: Some(order.site.facing),
                },
            );
        }
        Some(work)
    }

    /// Plan and submit one building, applying the extra exit checks to plants.
    #[allow(clippy::too_many_arguments)]
    pub(super) fn build_near(
        &mut self,
        ai: &Native,
        world: &World,
        builder: Unit,
        def: DefId,
        task: Task,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        let order = if matches!(task, Task::Tech | Task::Factory) {
            self.plan_factory(ai, world, builder, def, task, &[])
        } else {
            self.plan_near(ai, def, task, builder.point, &self.reserved_ground())
        };
        self.issue_one(ai, builder, order, frame, decision_id, tracer)
    }

    /// Claim the builder only if both placement and command submission succeed.
    pub(super) fn issue_one(
        &mut self,
        ai: &Native,
        builder: Unit,
        order: Option<Planned>,
        frame: i32,
        decision_id: Option<u64>,
        tracer: &mut Tracer,
    ) -> bool {
        if let Some(work) = order
            .and_then(|order| self.issue(ai, builder, order, frame, false, decision_id, tracer))
        {
            self.work.insert(builder.id, work);
            true
        } else {
            false
        }
    }

    /// Match a rejected location within the tolerance of engine grid snapping.
    pub(super) fn site_on_cooldown(&self, def: DefId, point: Point) -> bool {
        self.retry_sites
            .iter()
            .any(|&(kind, blocked, _)| kind == def && blocked.distance(point) <= SITE_TOLERANCE)
    }

    /// Pick the closest interrupted foundation of the requested type whose
    /// cooldown has expired. The returned copy belongs to the current tick.
    pub(super) fn resumable(&self, def: DefId, point: Point, radius: f32) -> Option<Unit> {
        self.abandoned
            .values()
            .copied()
            .filter(|unit| {
                unit.def == def
                    && unit.point.distance(point) <= radius
                    && !self.site_on_cooldown(def, unit.point)
            })
            .min_by(|a, b| a.point.distance(point).total_cmp(&b.point.distance(point)))
    }
}
