//! Survey's build order and expansion policy, driven by periodic Recoil snapshots.

// Child modules implement separate parts of Survey. They all borrow the
// same per-team state. Only the event handlers below are visible to lib.rs.
mod construction;
mod development;
mod industry;
mod lanes;
mod opening;
mod recovery;
mod support;
mod tech;

use crate::air_model::{self, AIR_FEATURE_NAMES, AirInputs, AirModel};
use crate::assault::{Assault, AssaultMap, MICRO_INTERVAL};
use crate::defense::{DefenseBuild, PlanningArea};
use crate::defense_model::{self, DefenseModels};
use crate::economy::Economy;
use crate::egress::{BaseRing, FactoryLanes};
use crate::factory::{self, FACTORY_FEATURE_NAMES, FactoryKind, FactoryModel};
use crate::high_ground::{self, Strongpoint};
use crate::hysteresis::{Held, Hold};
use crate::mission_model::{self, MissionModel};
use crate::native::{DefId, Native, Site, Unit, UnitId};
use crate::navigation::RegionCache;
use crate::placement::{self, Exit, FactorySearch, Rect};
use crate::pressure::MilitaryPressure;
use crate::production::Line;
use crate::strategy::{self, Cluster, Deposit, EnemyStartBox, ExtractorCost, Point, Strategy};
use crate::tech_model::{self, TechModel};
use crate::technology::Technology;
use crate::terrain::Terrain;
use crate::trace::{
    BranchStep, DecisionRecord, PerceptronCandidate, PerceptronEval, SiteSnapshot, TraceConfig,
    Tracer,
};
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

const STRONG_AVERAGE_WIND: f32 = 7.0;
const ORDER_SETTLE_FRAMES: i32 = 120;
const TRAVEL_STALL_FRAMES: i32 = 900;
const BUILD_STALL_FRAMES: i32 = 3_600;
const SITE_RETRY_FRAMES: i32 = 2_700;
const SITE_TOLERANCE: f32 = 32.0;
const BUILD_POSITION_TOLERANCE: f32 = 8.0;
/// A closer enemy changes the distance policy at once. Relaxing it takes 45
/// seconds with no closer reading, then one at least 150 units farther out.
const POLICY_HOLD: Hold = Hold {
    min_frames: 1_350,
    margin: 150.0,
};

/// Unit definition IDs discovered from the commander's legal build tree.
struct Kit {
    kind: FactoryKind,
    mex: DefId,
    solar: DefId,
    wind: Option<DefId>,
    tide: Option<DefId>,
    factory: DefId,
    constructor: DefId,
    basic_line: Line,
    advanced_line: Option<Line>,
    tech: Option<DefId>,
}

impl Kit {
    /// Select the first complete, supported opening from the ordered preferences.
    fn discover(
        ai: &Native,
        commander: Unit,
        prefix: &str,
        preferences: [FactoryKind; 4],
    ) -> Result<Self, String> {
        use FactoryKind::{Air, Bot, Vehicle, Water};
        let name = ai.name(commander.def);
        let find = |suffix| ai.def(&format!("{prefix}{suffix}"));
        let require = |suffix, options: &[DefId], builder: &str| {
            find(suffix)
                .filter(|id| options.contains(id))
                .ok_or_else(|| format!("{builder} cannot build {prefix}{suffix}"))
        };
        let commander_options = ai.build_options(commander.def);
        let mex = require("mex", &commander_options, &name)?;
        let solar = require("solar", &commander_options, &name)?;
        let wind = find("win").filter(|id| commander_options.contains(id) && ai.supports_wind());
        let tide = find("tide").filter(|id| commander_options.contains(id) && ai.supports_tide());
        preferences
            .into_iter()
            .find_map(|kind| {
                let (factory, constructor, tech) = match kind {
                    Bot => ("lab", "ck", "alab"),
                    Vehicle => ("vp", "cv", "avp"),
                    Air => ("ap", "ca", "aap"),
                    Water if prefix == "leg" => ("sy", "navyconship", "advshipyard"),
                    Water => ("sy", "cs", "asy"),
                };
                let factory = find(factory).filter(|id| commander_options.contains(id))?;
                let factory_options = ai.build_options(factory);
                let constructor = find(constructor).filter(|id| factory_options.contains(id))?;
                let constructor_options = ai.build_options(constructor);
                let tech = find(tech).filter(|id| constructor_options.contains(id));
                let basic_line = Line::discover(ai, kind, prefix, factory, false);
                let advanced_line = tech
                    .filter(|_| kind != Air)
                    .map(|def| Line::discover(ai, kind, prefix, def, true));
                Some(Self {
                    kind,
                    mex,
                    solar,
                    wind,
                    tide,
                    factory,
                    constructor,
                    basic_line,
                    advanced_line,
                    tech,
                })
            })
            .ok_or_else(|| format!("{name} lacks a supported factory and constructor"))
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Opening {
    Cover { since_solar: u8, made_solar: bool },
    Factory,
    PlanPower,
    Power { wind: u8, solar: u8 },
    Tidal,
    Done,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Task {
    Mex(usize),
    Solar,
    Factory,
    PowerWind,
    PowerSolar,
    PowerTidal,
    Expansion(usize),
    Energy,
    Fusion,
    Converter,
    FactorySupport,
    Defense,
    Tech,
    UpgradeMex(usize),
    AirFactory,
}

/// A submitted building order, tracked by the builder's live unit ID.
/// The target ID is unknown until Recoil reports the resulting foundation.
struct Work {
    task: Task,
    def: DefId,
    point: Point,
    issued: i32,
    target: Option<UnitId>,
    created: Vec<UnitId>,
    last_progress: i32,
    closest: f32,
    build_progress: f32,
    move_failed: bool,
    lost_target: bool,
    lost_builder: bool,
    exit: Option<Exit>,
    footprint: Option<Rect>,
    decision_id: Option<u64>,
}

#[derive(Debug, PartialEq, Eq)]
enum WorkStatus {
    Active,
    Complete(UnitId),
    Interrupted(&'static str),
}

impl Work {
    fn new(task: Task, def: DefId, point: Point, builder: Point, frame: i32) -> Self {
        Self {
            task,
            def,
            point,
            issued: frame,
            target: None,
            created: Vec::new(),
            last_progress: frame,
            closest: builder.distance(point),
            build_progress: 0.0,
            move_failed: false,
            lost_target: false,
            lost_builder: false,
            exit: None,
            footprint: None,
            decision_id: None,
        }
    }

    /// Begin stall tracking when a queued order reaches the front. The time spent
    /// waiting for earlier builds does not count as travel time.
    fn activate(&mut self, builder: Point, frame: i32) {
        self.issued = frame;
        self.last_progress = frame;
        self.closest = builder.distance(self.point);
        self.move_failed = false;
    }

    /// Accept only a creation reported for this builder at the planned site and
    /// of the expected type. A neighboring structure cannot complete the task.
    fn resolve_target(&mut self, world: &World, frame: i32) -> Option<UnitId> {
        if self.target.is_some() || self.created.is_empty() {
            return None;
        }
        // The creation event supplies the builder identity. Check definition
        // and placement to reject any other creation attributed to that builder.
        self.target = self
            .created
            .drain(..)
            .filter_map(|id| world.unit(id))
            .find(|unit| {
                unit.def == self.def && unit.point.distance(self.point) <= BUILD_POSITION_TOLERANCE
            })
            .map(|unit| unit.id);
        if self.target.is_some() {
            self.last_progress = frame;
            self.move_failed = false;
        }
        self.target
    }

    /// Resolve completion and casualties before testing progress. Use separate
    /// deadlines for travel and active construction, both in simulation frames.
    fn status(
        &mut self,
        frame: i32,
        builder: Option<(Unit, bool)>,
        target: Option<(Unit, f32)>,
    ) -> WorkStatus {
        if self.lost_target || (self.target.is_some() && target.is_none()) {
            return WorkStatus::Interrupted("construction lost");
        }
        if let Some((unit, _)) = target.filter(|(unit, _)| unit.ready) {
            return WorkStatus::Complete(unit.id);
        }
        let Some((builder, idle)) = builder.filter(|_| !self.lost_builder) else {
            return WorkStatus::Interrupted("builder lost");
        };
        if idle && frame - self.issued >= ORDER_SETTLE_FRAMES {
            return WorkStatus::Interrupted("order ended");
        }
        let distance = builder.point.distance(self.point);
        let progress = target.map_or(0.0, |(_, progress)| progress);
        if distance + 8.0 <= self.closest || progress > self.build_progress {
            self.closest = self.closest.min(distance);
            self.build_progress = self.build_progress.max(progress);
            self.last_progress = frame;
            self.move_failed = false;
        }
        let since_progress = frame - self.last_progress;
        if self.move_failed && since_progress >= ORDER_SETTLE_FRAMES {
            return WorkStatus::Interrupted("movement failed");
        }
        let limit = if self.target.is_some() {
            BUILD_STALL_FRAMES
        } else {
            TRAVEL_STALL_FRAMES
        };
        if since_progress >= limit {
            return WorkStatus::Interrupted(if self.target.is_some() {
                "construction stalled"
            } else {
                "travel stalled"
            });
        }
        WorkStatus::Active
    }
}

impl Task {
    fn deposit(self) -> Option<usize> {
        match self {
            Self::Mex(index) | Self::Expansion(index) | Self::UpgradeMex(index) => Some(index),
            _ => None,
        }
    }
}

/// A single observation shared by all builders. The team vector belongs
/// to this tick. Pending orders are recorded separately in Survey::work
/// because they won't appear in the engine until a later tick.
struct World {
    economy: Economy,
    enemy_air: Option<DefId>,
    dangers: Vec<recovery::Danger>,
    team: Vec<Unit>,
    occupied: Vec<bool>,
    visible: Vec<Unit>,
    hostiles: Vec<Point>,
    sightings: Vec<Point>,
}

#[derive(Clone, Copy)]
struct Planned {
    task: Task,
    def: DefId,
    site: Site,
    target: Option<UnitId>,
    exit: Option<Exit>,
}

impl Planned {
    fn new(task: Task, def: DefId, site: Site) -> Self {
        Self {
            task,
            def,
            site,
            target: None,
            exit: None,
        }
    }
}

impl World {
    /// Look up one live instance, including an unfinished foundation.
    fn unit(&self, id: UnitId) -> Option<Unit> {
        self.team.iter().find(|u| u.id == id).copied()
    }

    /// Get a completed instance of this catalog definition.
    fn ready(&self, def: DefId) -> Option<Unit> {
        self.team.iter().find(|u| u.def == def && u.ready).copied()
    }

    /// Count foundations too so a pending delivery consumes one quota slot.
    fn count(&self, def: DefId) -> usize {
        self.team.iter().filter(|u| u.def == def).count()
    }
}

/// React to an approaching enemy immediately and to a receding one slowly, so
/// a scout passing by doesn't swing force targets and tech timing back and
/// forth. Every closer reading restarts the quiet period.
fn plan_for_distance(held: &mut Held<f32>, measured: f32, frame: i32) {
    let current = held.get();
    held.offer(
        POLICY_HOLD,
        frame,
        measured,
        Some(f64::from(measured - current)),
        measured < current,
    );
}

/// State for one native AI instance. Survey is initialized lazily when the
/// player's commander first exists in a team snapshot.
pub struct Bot {
    ai: Native,
    perceptron: FactoryModel,
    models: DevelopmentModels,
    survey: Option<Survey>,
    diagnosed_start: bool,
    profile_name: String,
    last_frame: i32,
    tracer: Tracer,
}

struct DevelopmentModels {
    defense: DefenseModels,
    air: AirModel,
    mission: MissionModel,
    tech: TechModel,
}

/// Both model loaders return a validated policy or fall back independently.
/// FnOnce lets each closure consume its inputs since it runs at most once.
fn load_model<T>(
    ai: &Native,
    file: &str,
    parse: impl FnOnce(&str) -> Result<T, String>,
    fallback: impl FnOnce() -> T,
) -> T {
    match ai
        .config(file)
        .map_err(|error| error.to_string())
        .and_then(|json| parse(&json))
    {
        Ok(model) => {
            ai.log(&format!("loaded {file}"));
            model
        }
        Err(error) => {
            ai.log(&format!("using embedded {file}: {error}"));
            fallback()
        }
    }
}

impl Bot {
    /// Load editable models once. Bad files fall back to embedded weights
    /// so a profile mistake cannot leave the team without orders.
    pub fn new(ai: Native) -> Self {
        let profile = ai.option(c"profile");
        let profile_name = if profile.is_empty() || profile == "survey" {
            "survey".to_owned()
        } else {
            ai.log(&format!("unknown profile {profile:?}; using survey"));
            "survey".to_owned()
        };
        let trace_cfg = TraceConfig::from_ai(&ai, &profile_name);
        let mut tracer = Tracer::from_config(&trace_cfg, ai.id);
        let perceptron = match ai
            .config(factory::WEIGHTS_FILE)
            .map_err(|error| error.to_string())
            .and_then(|json| FactoryModel::parse(&json))
        {
            Ok(model) => {
                ai.log("loaded factory weights from profile JSON");
                model
            }
            Err(error) => {
                ai.log(&format!("using embedded factory weights: {error}"));
                factory::default_model()
            }
        };
        let models = DevelopmentModels {
            defense: load_model(
                &ai,
                defense_model::WEIGHTS_FILE,
                DefenseModels::parse,
                DefenseModels::default_model,
            ),
            air: load_model(
                &ai,
                air_model::WEIGHTS_FILE,
                AirModel::parse,
                AirModel::embedded,
            ),
            mission: load_model(
                &ai,
                mission_model::WEIGHTS_FILE,
                MissionModel::parse,
                MissionModel::embedded,
            ),
            tech: load_model(
                &ai,
                tech_model::WEIGHTS_FILE,
                TechModel::parse,
                TechModel::embedded,
            ),
        };
        ai.log("Native profile loaded: survey");
        if let Some(port) = tracer.live_port() {
            let msg = format!("telemetry live tap listening on 127.0.0.1:{port}");
            ai.log(&msg);
            tracer.log(0, &msg);
        }
        Self {
            ai,
            perceptron,
            models,
            survey: None,
            diagnosed_start: false,
            profile_name,
            last_frame: 0,
            tracer,
        }
    }

    /// Recoil runs at 30 simulation frames per second. Combat runs three
    /// times per second and economic planning once per second. Both share
    /// the team observation when their updates coincide.
    pub fn update(&mut self, frame: i32) {
        if frame < 30 || frame % MICRO_INTERVAL != 0 {
            return;
        }
        self.last_frame = frame;
        if frame % 30 != 0 {
            if let Some(survey) = &mut self.survey {
                if survey.assault.has_squads() {
                    survey.assault_update(
                        &self.ai,
                        &self.models.mission,
                        frame,
                        None,
                        &self.ai.visible_enemies(),
                        &mut self.tracer,
                    );
                }
            }
            return;
        }
        let team = self.ai.team();
        if self.tracer.enabled() {
            let ids: Vec<_> = team.iter().map(|u| u.id).collect();
            self.tracer.sync_units(&ids, frame);
        }
        if self.survey.is_none() {
            if let Some(commander) = team.iter().copied().find(|u| {
                u.ready
                    && self
                        .ai
                        .name(u.def)
                        .get(3..)
                        .is_some_and(|suffix| suffix.starts_with("com"))
            }) {
                match Survey::new(
                    &self.ai,
                    &self.perceptron,
                    &self.models,
                    &self.profile_name,
                    commander,
                    frame,
                    &mut self.tracer,
                ) {
                    Ok(survey) => self.survey = Some(survey),
                    Err(error) if !self.diagnosed_start => {
                        let msg = format!("waiting for a supported commander: {error}");
                        self.ai.log(&msg);
                        self.tracer.log(frame, &msg);
                        self.diagnosed_start = true;
                    }
                    Err(_) => (),
                }
            } else if frame >= 300 && !self.diagnosed_start {
                let names: Vec<_> = team.iter().map(|unit| self.ai.name(unit.def)).collect();
                let msg = format!("waiting for a finished commander, team units={names:?}");
                self.ai.log(&msg);
                self.tracer.log(frame, &msg);
                self.diagnosed_start = true;
            }
        }
        if let Some(survey) = &mut self.survey {
            survey.update(&self.ai, &self.models, frame, team, &mut self.tracer);
        }
    }

    /// Capture the builder link here. On the next snapshot the ledger also
    /// checks the created unit's definition and position before claiming it.
    pub fn unit_created(&mut self, unit: UnitId, builder: UnitId) {
        self.tracer.note_unit_born(unit, self.last_frame);
        if let Some(survey) = &mut self.survey {
            if let Some(work) = survey.work.get_mut(&builder) {
                work.created.push(unit);
            }
            if builder == survey.commander {
                for work in &mut survey.commander_queue {
                    work.created.push(unit);
                }
            }
        }
    }

    /// Invalidate a squad order immediately. A construction order receives
    /// a grace period because a later pathfinding retry can still succeed.
    pub fn unit_move_failed(&mut self, unit: UnitId) {
        if let Some(survey) = &mut self.survey {
            survey.assault.move_failed(unit);
        }
        if let Some(work) = self
            .survey
            .as_mut()
            .and_then(|survey| survey.work.get_mut(&unit))
        {
            work.move_failed = true;
        }
    }

    /// Retire identity-based state before Recoil can reuse the unit ID.
    /// Mark affected work so reconciliation can recover its reservations.
    pub fn unit_destroyed(&mut self, unit: UnitId) {
        self.tracer.retire_unit(unit);
        if let Some(survey) = &mut self.survey {
            survey.assault.remove_member(unit);
            survey.abandoned.remove(&unit);
            if survey.assisting_construction == Some(unit) {
                survey.assisting_construction = None;
            }
            if survey.held_factory == Some(unit) {
                survey.held_factory = None;
            }
            survey.rest_until.remove(&unit);
            if survey.preloaded_factory == Some(unit) {
                survey.preloaded_factory = None;
            }
            survey.factory_exits.remove(&unit);
            survey
                .production_requests
                .retain(|&(factory, _), _| factory != unit);
            survey.air_batch.retain(|&(factory, _)| factory != unit);
            if let Some(work) = survey.work.get_mut(&unit) {
                work.lost_builder = true;
            }
            for work in survey.work.values_mut().chain(&mut survey.commander_queue) {
                work.created.retain(|&created| created != unit);
                work.lost_target |= work.target == Some(unit);
            }
        }
    }

    /// A confirmed loss supersedes remembered sightings, including in fog.
    pub fn enemy_destroyed(&mut self, unit: UnitId) {
        if let Some(survey) = &mut self.survey {
            survey.assault.remove_enemy(unit);
        }
    }
}

/// Per-team decision state. The map and unit catalogs live for the match.
/// At most one active Work exists per builder. Only the commander can have
/// an additional ordered tail, stored separately in `commander_queue`.
struct Survey {
    kit: Kit,
    prefix: String,
    technology: Technology,
    air_started: bool,
    air_batch: BTreeSet<(UnitId, DefId)>,
    production_requests: BTreeMap<(UnitId, DefId), i32>,
    builder_routes: RegionCache,
    defense_pending: VecDeque<DefenseBuild>,
    next_defense: i32,
    defense_idle_since: Option<i32>,
    commander: UnitId,
    base: Point,
    expected: Vec<Point>,
    spots: Vec<Deposit>,
    clusters: Vec<Cluster>,
    passages: Vec<crate::chokepoint::Chokepoint>,
    strongpoints: Vec<Strongpoint>,
    opening_cluster: Option<usize>,
    opening: Opening,
    blocked_in_opening: BTreeSet<usize>,
    retry_spot: BTreeMap<usize, i32>,
    retry_sites: Vec<(DefId, Point, i32)>,
    abandoned: BTreeMap<UnitId, Unit>,
    // Builders that repeatedly cannot leave a site yield work to their peers.
    rest_until: BTreeMap<UnitId, i32>,
    /// Map feature IDs to the earliest frame at which another builder can try.
    salvage_until: BTreeMap<i32, i32>,
    next_restoration: i32,
    commander_rest_until: i32,
    work: BTreeMap<UnitId, Work>,
    commander_queue: VecDeque<Work>,
    factory_exits: BTreeMap<UnitId, Exit>,
    /// Ways out of the base per factory type. `None` if the type builds nothing
    /// that needs one, or no terrain leads out of the base.
    lanes: BTreeMap<DefId, Option<FactoryLanes>>,
    ring: BaseRing,
    /// Ground the current lanes need kept clear.
    corridors: Vec<Rect>,
    /// How hard the enemy is pressing, and the tech decision that follows.
    pressure: MilitaryPressure,
    tech_approved: bool,
    tech_score: f64,
    terrain: Option<Terrain>,
    assault: Assault,
    preloaded_factory: Option<UnitId>,
    held_factory: Option<UnitId>,
    last_air_threat: Option<(DefId, i32)>,
    first_constructor_finished: bool,
    assisting_construction: Option<UnitId>,
    /// The enemy distance that economic strategy currently plans around.
    hostile_distance: Held<f32>,
    last_policy: Option<(usize, usize)>,
    last_defense_sites: Vec<SiteSnapshot>,
    last_air_eval: Option<serde_json::Value>,
}

fn log_msg(ai: &Native, tracer: &mut Tracer, frame: i32, msg: &str) {
    ai.log(msg);
    tracer.log(frame, msg);
}

impl Survey {
    /// Discover legal production chains and survey the immutable starting
    /// terrain once, before taking ownership of any commander orders.
    fn new(
        ai: &Native,
        perceptron: &FactoryModel,
        models: &DevelopmentModels,
        profile_name: &str,
        commander: Unit,
        frame: i32,
        tracer: &mut Tracer,
    ) -> Result<Self, String> {
        let name = ai.name(commander.def);
        let prefix = name
            .get(..3)
            .filter(|&prefix| ["arm", "cor", "leg"].contains(&prefix))
            .ok_or_else(|| format!("unsupported commander {name}"))?;
        let mex = ai
            .def(&format!("{prefix}mex"))
            .ok_or_else(|| format!("no extractor for {name}"))?;
        let (source, spots) = ai.deposits(mex);
        let costs = ExtractorCost {
            metal: ai.cost(mex, ai.metal),
            energy: ai.cost(mex, ai.energy),
            build_seconds: ai.build_time(mex, commander.def),
            speed: ai.speed(commander.def),
        };
        let clusters = strategy::clusters(&spots, 520.0, costs);
        let terrain = ai.terrain();
        let factory::MapSurvey {
            preferences,
            passages,
            vehicle_access,
            bot_access,
            movements,
            wet_start,
            reason,
        } = factory::survey(
            ai,
            terrain.as_ref(),
            perceptron,
            commander.point,
            &spots,
            &clusters,
        );
        let strongpoints = terrain.as_ref().map_or_else(Vec::new, |terrain| {
            high_ground::strongpoints(&high_ground::hilltops(terrain), &passages)
        });
        log_msg(
            ai,
            tracer,
            frame,
            &format!(
                "found {} hilltops and passages to fortify",
                strongpoints.len()
            ),
        );
        let kit = Kit::discover(ai, commander, prefix, preferences)?;
        let technology = Technology::discover(
            ai,
            prefix,
            kit.kind,
            kit.tech,
            kit.constructor,
            commander.def,
        );
        log_msg(
            ai,
            tracer,
            frame,
            &format!(
                "selected factory {:?} {} (preferred {:?}, start_elevation={:.1})",
                kit.kind,
                ai.name(kit.factory),
                preferences[0],
                ai.elevation(commander.point),
            ),
        );
        let opening = if kit.kind == FactoryKind::Water && kit.tide.is_none() {
            Opening::Factory
        } else {
            Opening::Cover {
                since_solar: 0,
                made_solar: false,
            }
        };
        let opposing = ai.opposing_allies(ai.my_ally());
        let script = ai.setup_script();
        let expected = strategy::starting_hostiles(
            &script,
            |ally| opposing.contains(&ally),
            commander.point,
            ai.map_size(),
        );
        let starts =
            strategy::enemy_start_boxes(&script, |ally| opposing.contains(&ally), ai.map_size());
        let ring = BaseRing::new(commander.point, &expected);
        let assault = Assault::new(
            starts.clone(),
            expected.clone(),
            commander.point,
            ai.map_size(),
            &spots,
        );
        let mut hostiles = expected.clone();
        hostiles.extend(ai.enemies());
        let opening_cluster = clusters
            .iter()
            .enumerate()
            .filter(|(_, cluster)| {
                kit.kind != FactoryKind::Water
                    || (cluster.center.distance(commander.point) <= 1_200.0
                        && cluster
                            .deposits
                            .iter()
                            .all(|&index| ai.elevation(spots[index].point) <= -15.0))
            })
            .min_by(|(_, a), (_, b)| {
                let score = |cluster: &Cluster| {
                    let range = commander.point.distance(cluster.center);
                    // Keep the opening close to the start, even if a distant field is very rich.
                    (
                        range > 750.0,
                        strategy::cluster_priority(cluster, commander.point, &hostiles, true),
                    )
                };
                let (far_a, value_a) = score(a);
                let (far_b, value_b) = score(b);
                far_a.cmp(&far_b).then_with(|| value_b.total_cmp(&value_a))
            })
            .map(|(index, _)| index);
        log_msg(
            ai,
            tracer,
            frame,
            &format!(
                "mapped {} deposits in {} clusters via {source}",
                spots.len(),
                clusters.len()
            ),
        );
        if let Some(index) = opening_cluster {
            let cluster = &clusters[index];
            log_msg(
                ai,
                tracer,
                frame,
                &format!(
                    "opening cluster {index} center=({:.0},{:.0}) deposits={} income={:.2} width={:.0} full_cost={:.0}M/{:.0}E worker_seconds={:.1} quality={:.4} hostile_distance={:.0}",
                    cluster.center.x,
                    cluster.center.z,
                    cluster.deposits.len(),
                    cluster.income,
                    cluster.width,
                    cluster.metal,
                    cluster.energy,
                    cluster.worker_seconds,
                    cluster.quality,
                    strategy::hostile_distance(cluster.center, &hostiles),
                ),
            );
        }
        if tracer.enabled() {
            let map_size = ai.map_size();
            let boxes: Vec<[f32; 4]> = starts
                .iter()
                .map(|b: &EnemyStartBox| [b.min.x, b.min.z, b.max.x, b.max.z])
                .collect();
            let expected_pts: Vec<[f32; 2]> = expected.iter().map(|p| [p.x, p.z]).collect();
            tracer.emit_pinned(
                frame,
                "init",
                json!({
                    "profile": profile_name,
                    "faction": prefix,
                    "map_size": [map_size.x, map_size.z],
                    "base": [commander.point.x, commander.point.z],
                    "expected_hostiles": expected_pts,
                    "enemy_start_boxes": boxes,
                    "models": {
                        "factory": perceptron.to_weights(),
                        "defense": models.defense.to_json(),
                        "air": models.air.to_json(),
                        "mission": models.mission.to_json(),
                        "tech": models.tech.to_json(),
                    },
                }),
            );
            let deposits_json: Vec<_> = spots
                .iter()
                .enumerate()
                .map(|(id, d)| json!({ "id": id, "x": d.point.x, "z": d.point.z, "income": d.income }))
                .collect();
            let clusters_json: Vec<_> = clusters
                .iter()
                .enumerate()
                .map(|(id, c)| {
                    json!({
                        "id": id,
                        "x": c.center.x,
                        "z": c.center.z,
                        "width": c.width,
                        "income": c.income,
                        "metal": c.metal,
                        "energy": c.energy,
                        "worker_seconds": c.worker_seconds,
                        "quality": c.quality,
                        "deposits": c.deposits,
                        "opening": opening_cluster == Some(id),
                    })
                })
                .collect();
            let passages_json: Vec<_> = passages
                .iter()
                .map(|p| {
                    json!({
                        "x": p.center.x,
                        "z": p.center.z,
                        "width": p.width,
                        "score": p.score,
                        "detour": p.detour,
                        "anchors": [[p.anchors[0].x, p.anchors[0].z], [p.anchors[1].x, p.anchors[1].z]],
                    })
                })
                .collect();
            let terrain_grid = terrain.as_ref().zip(movements).map(|(t, [veh, bot])| {
                let (w, h, cell_size, veh_rows) = t.sample_passability_grid(veh, 64);
                let (_, _, _, bot_rows) = t.sample_passability_grid(bot, 64);
                json!({
                    "w": w,
                    "h": h,
                    "cell_size": cell_size,
                    "vehicle_rows": veh_rows,
                    "bot_rows": bot_rows,
                })
            });
            tracer.emit_pinned(
                frame,
                "map_survey",
                json!({
                    "source": source,
                    "deposits": deposits_json,
                    "clusters": clusters_json,
                    "passages": passages_json,
                    "strongpoints": strongpoints,
                    "access": {
                        "vehicle": vehicle_access,
                        "bot": bot_access,
                        "preferred": preferences[0],
                        "selected": kit.kind,
                        "selected_def": ai.name(kit.factory),
                        "wet_start": wet_start,
                        "reason": reason,
                    },
                    "terrain_grid": terrain_grid,
                }),
            );
            let mut candidates = Vec::new();
            if let Some(veh) = vehicle_access {
                candidates.push(PerceptronCandidate {
                    label: "Vehicle".into(),
                    threshold: None,
                    accepted: kit.kind == FactoryKind::Vehicle,
                    note: Some(format!("terrain={:.3} metal={:.3}", veh.terrain, veh.metal)),
                    trace: perceptron.trace(veh.inputs()),
                });
            }
            if let Some(bot) = bot_access {
                candidates.push(PerceptronCandidate {
                    label: "Bot".into(),
                    threshold: None,
                    accepted: kit.kind == FactoryKind::Bot,
                    note: Some(format!("terrain={:.3} metal={:.3}", bot.terrain, bot.metal)),
                    trace: perceptron.trace(bot.inputs()),
                });
            }
            let perceptrons = if candidates.is_empty() {
                Vec::new()
            } else {
                vec![PerceptronEval {
                    model: "factory",
                    feature_names: FACTORY_FEATURE_NAMES.to_vec(),
                    candidates,
                }]
            };
            let decision_id = tracer.next_decision_id();
            tracer.decision(
                frame,
                DecisionRecord {
                    decision_id,
                    category: "factory_choice",
                    actor_id: Some(commander.id),
                    actor_key: Some(tracer.unit_key(commander.id)),
                    pos: Some([commander.point.x, commander.point.z]),
                    outcome: "accepted",
                    summary: format!(
                        "selected {:?} ({}) via {reason}",
                        kit.kind,
                        ai.name(kit.factory)
                    ),
                    cascade: vec![
                        BranchStep {
                            name: "wet_start",
                            status: if wet_start { "accepted" } else { "rejected" },
                            reason: format!("elevation={:.1}", ai.elevation(commander.point)),
                        },
                        BranchStep {
                            name: "terrain_thresholds",
                            status: if reason.starts_with("perceptron") {
                                "rejected"
                            } else if wet_start {
                                "skipped"
                            } else {
                                "accepted"
                            },
                            reason: reason.to_owned(),
                        },
                        BranchStep {
                            name: "factory_perceptron",
                            status: if reason.starts_with("perceptron") {
                                "accepted"
                            } else {
                                "skipped"
                            },
                            reason: reason.to_owned(),
                        },
                    ],
                    perceptrons,
                    vetoes: Vec::new(),
                    test_fixture: vehicle_access.zip(bot_access).map(|(v, b)| {
                        json!({
                            "kind": "factory",
                            "wet_start": wet_start,
                            "vehicle": v,
                            "bot": b,
                            "selected": kit.kind,
                        })
                    }),
                },
            );
        }
        Ok(Self {
            kit,
            prefix: prefix.into(),
            technology,
            air_started: false,
            air_batch: BTreeSet::new(),
            production_requests: BTreeMap::new(),
            builder_routes: RegionCache::default(),
            defense_pending: VecDeque::new(),
            next_defense: 0,
            defense_idle_since: None,
            commander: commander.id,
            base: commander.point,
            expected,
            spots,
            clusters,
            passages,
            strongpoints,
            opening_cluster,
            opening,
            blocked_in_opening: BTreeSet::new(),
            retry_spot: BTreeMap::new(),
            retry_sites: Vec::new(),
            abandoned: BTreeMap::new(),
            rest_until: BTreeMap::new(),
            salvage_until: BTreeMap::new(),
            next_restoration: 0,
            commander_rest_until: 0,
            work: BTreeMap::new(),
            commander_queue: VecDeque::new(),
            factory_exits: BTreeMap::new(),
            lanes: BTreeMap::new(),
            ring,
            corridors: Vec::new(),
            pressure: MilitaryPressure::default(),
            tech_approved: false,
            tech_score: 0.0,
            terrain,
            assault,
            preloaded_factory: None,
            held_factory: None,
            last_air_threat: None,
            first_constructor_finished: false,
            assisting_construction: None,
            hostile_distance: Held::new(f32::INFINITY, frame),
            last_policy: None,
            last_defense_sites: Vec::new(),
            last_air_eval: None,
        })
    }

    /// Pass large map data by shared reference. Supplying a team slice
    /// requests membership reconciliation in addition to tactical orders.
    fn assault_update(
        &mut self,
        ai: &Native,
        model: &MissionModel,
        frame: i32,
        team: Option<&[Unit]>,
        visible: &[Unit],
        tracer: &mut Tracer,
    ) {
        self.assault.update(
            ai,
            AssaultMap {
                home: self.base,
                mission_model: model,
                extractor: self.kit.mex,
                terrain: self.terrain.as_ref(),
                clusters: &self.clusters,
                deposits: &self.spots,
                strongpoints: &self.strongpoints,
            },
            team,
            visible,
            frame,
            tracer,
        );
    }

    /// Collect one consistent view for all economic decisions. Radar gives
    /// approximate positions. Only sighted units contribute types and ranges.
    fn observe(
        &mut self,
        ai: &Native,
        model: &MissionModel,
        frame: i32,
        team: Vec<Unit>,
        tracer: &mut Tracer,
    ) -> World {
        let sightings = ai.enemies();
        let mut hostiles = self.expected.clone();
        hostiles.extend_from_slice(&sightings);
        let visible = ai.visible_enemies();
        self.assault_update(ai, model, frame, Some(&team), &visible, tracer);
        // Retain the last aircraft model for 90 seconds so air defense
        // can respond between passes. This stores no position or target ID.
        if let Some(unit) = visible.iter().find(|u| ai.flies(u.def)) {
            self.last_air_threat = Some((unit.def, frame));
        }
        World {
            economy: Economy::read(ai),
            enemy_air: self
                .last_air_threat
                .filter(|(_, seen)| frame - seen < 90 * 30)
                .map(|(def, _)| def),
            dangers: recovery::Danger::observed(ai, &visible, self.kit.factory),
            team,
            visible,
            occupied: strategy::occupied_deposits(
                &self.spots,
                &ai.extractor_positions(),
                (ai.extractor_radius() * 0.6).clamp(32.0, 64.0),
            ),
            hostiles,
            sightings,
        }
    }

    /// Recompute the distance policy each second but only log changes that
    /// cross an integer production or defense target.
    fn policy(&mut self, ai: &Native, world: &World, frame: i32, tracer: &mut Tracer) -> Strategy {
        let measured = strategy::hostile_distance(self.base, &world.hostiles);
        plan_for_distance(&mut self.hostile_distance, measured, frame);
        let distance = self.hostile_distance.get();
        let strategy = Strategy::from_distance(distance);
        let policy = (strategy.combat_target, strategy.defense_target);
        if self.last_policy != Some(policy) {
            log_msg(
                ai,
                tracer,
                frame,
                &format!(
                    "policy frame={frame} hostile_distance={distance:.0} measured={measured:.0} tech_slope={:.2} combat_target={} defense_target={}",
                    strategy.tech_slope, policy.0, policy.1,
                ),
            );
            self.last_policy = Some(policy);
        }
        strategy
    }

    /// The opening owns the commander until its last accepted power order
    /// completes. Preload production during construction and release WAIT
    /// even if the commander has died. True means defer normal planning.
    fn handle_opening(
        &mut self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        frame: i32,
        tracer: &mut Tracer,
    ) -> bool {
        let commander = world.unit(self.commander);
        if let Some(underway) = world
            .team
            .iter()
            .copied()
            .find(|u| u.def == self.kit.factory)
        {
            self.preload_factory(ai, world, strategy, underway, frame, tracer);
        }
        if self.opening == Opening::Done || commander.is_none() {
            if let Some(id) = self.held_factory {
                if world.unit(id).is_none() || !ai.waiting(id) {
                    self.held_factory = None;
                } else if ai.toggle_wait(id) {
                    self.held_factory = None;
                    log_msg(
                        ai,
                        tracer,
                        frame,
                        &format!(
                            "released opening production factory={id} after commander power batch"
                        ),
                    );
                }
            }
        }
        if self.opening != Opening::Done {
            if let Some(commander) = commander.filter(|&u| self.available(ai, u)) {
                self.open(ai, world, commander, frame, tracer);
            } else if commander.is_none() && world.ready(self.kit.factory).is_some() {
                self.opening = Opening::Done;
            }
            return true;
        }

        false
    }

    /// Run in dependency order. Reconcile the previous tick before assigning
    /// new work. Protect and rebuild first, then replenish forces and expand.
    fn update(
        &mut self,
        ai: &Native,
        models: &DevelopmentModels,
        frame: i32,
        team: Vec<Unit>,
        tracer: &mut Tracer,
    ) {
        let world = self.observe(ai, &models.mission, frame, team, tracer);
        let strategy = self.policy(ai, &world, frame, tracer);
        self.reconcile(ai, &world, frame, tracer);
        self.refresh_lanes(ai, &world);
        self.review_tech(ai, &world, &models.tech, frame, tracer);
        if self.handle_opening(ai, &world, &strategy, frame, tracer) {
            self.emit_snapshot(ai, &world, &strategy, frame, tracer);
            return;
        }
        let commander = world.unit(self.commander);
        let factory = world.ready(self.kit.factory);
        self.protect_commander(ai, &world, frame, tracer);
        self.protect_workers(ai, &world, frame, tracer);
        self.restore_factory(ai, &world, frame, tracer);
        if !self.first_constructor_finished {
            self.finish_first_constructor(
                ai,
                &world,
                commander,
                world.ready(self.kit.constructor),
                frame,
                tracer,
            );
        }
        if let Some(factory) = factory {
            self.produce(ai, &world, &strategy, factory, frame, tracer);
        }
        if !self.first_constructor_finished {
            self.emit_snapshot(ai, &world, &strategy, frame, tracer);
            return;
        }
        self.assign_towers(ai, &world, frame, tracer);
        self.progress_technology(ai, &world, &models.air, frame, tracer);
        self.assign_builders(ai, &world, &strategy, &models.defense, frame, tracer);
        self.emit_snapshot(ai, &world, &strategy, frame, tracer);
    }

    fn unit_role(&self, ai: &Native, unit: Unit) -> &'static str {
        if unit.id == self.commander {
            "commander"
        } else if unit.def == self.kit.constructor {
            "constructor"
        } else if self.technology.advanced_constructor == Some(unit.def) {
            "advanced_constructor"
        } else if unit.def == self.kit.factory {
            "factory"
        } else if self.kit.tech == Some(unit.def) {
            "tech_factory"
        } else if self.technology.air_factory == Some(unit.def) {
            "air_factory"
        } else if unit.def == self.kit.mex {
            "mex"
        } else if self.technology.advanced_mex == Some(unit.def) {
            "advanced_mex"
        } else if Some(unit.def) == self.kit.wind
            || unit.def == self.kit.solar
            || Some(unit.def) == self.kit.tide
            || self.technology.fusion == Some(unit.def)
        {
            "power"
        } else if self.technology.support_tower == Some(unit.def) {
            "tower"
        } else if self.technology.converter == Some(unit.def) {
            "converter"
        } else if ai.speed(unit.def) <= 0.0 && ai.combat_profile(unit.def).dps > 0.0 {
            "defense"
        } else if ai.combat_profile(unit.def).dps > 0.0 {
            "combat"
        } else {
            "other"
        }
    }

    /// Emit the 1 Hz belief snapshot for map rendering and aggregate diagnostics.
    fn emit_snapshot(
        &self,
        ai: &Native,
        world: &World,
        strategy: &Strategy,
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if !tracer.enabled() {
            return;
        }
        let econ = world.economy;
        let advanced = self.kit.tech.is_some_and(|id| world.count(id) > 0)
            || self.work.values().any(|work| work.task == Task::Tech);
        let units_json: Vec<_> = world
            .team
            .iter()
            .map(|&u| {
                json!({
                    "id": u.id,
                    "key": tracer.unit_key(u.id),
                    "def": ai.name(u.def),
                    "x": u.point.x,
                    "z": u.point.z,
                    "ready": u.ready,
                    "role": self.unit_role(ai, u),
                })
            })
            .collect();
        let mut work_json: Vec<_> = self
            .work
            .iter()
            .map(|(&builder_id, w)| {
                let limit = if w.target.is_some() {
                    BUILD_STALL_FRAMES
                } else {
                    TRAVEL_STALL_FRAMES
                };
                json!({
                    "builder_id": builder_id,
                    "builder_key": tracer.unit_key(builder_id),
                    "task": format!("{:?}", w.task),
                    "def": ai.name(w.def),
                    "x": w.point.x,
                    "z": w.point.z,
                    "issued": w.issued,
                    "last_progress": w.last_progress,
                    "build_progress": w.build_progress,
                    "target_id": w.target,
                    "stall_remaining_frames": (limit - (frame - w.last_progress)).max(0),
                    "queued": false,
                    "decision_id": w.decision_id,
                })
            })
            .collect();
        for w in &self.commander_queue {
            work_json.push(json!({
                "builder_id": self.commander,
                "builder_key": tracer.unit_key(self.commander),
                "task": format!("{:?}", w.task),
                "def": ai.name(w.def),
                "x": w.point.x,
                "z": w.point.z,
                "issued": w.issued,
                "last_progress": w.last_progress,
                "build_progress": w.build_progress,
                "target_id": w.target,
                "stall_remaining_frames": TRAVEL_STALL_FRAMES,
                "queued": true,
                "decision_id": w.decision_id,
            }));
        }
        let defense_pending_json: Vec<_> = self
            .defense_pending
            .iter()
            .map(|slot| {
                json!({
                    "def": ai.name(slot.def),
                    "x": slot.site.point.x,
                    "z": slot.site.point.z,
                    "facing": slot.site.facing,
                })
            })
            .collect();
        let exits_json: Vec<_> = self
            .factory_exits
            .iter()
            .map(|(&factory_id, exit)| {
                json!({
                    "factory_id": factory_id,
                    "min": [exit.area.min.x, exit.area.min.z],
                    "max": [exit.area.max.x, exit.area.max.z],
                    "rally": [exit.rally.x, exit.rally.z],
                })
            })
            .collect();
        let retry_sites_json: Vec<_> = self
            .retry_sites
            .iter()
            .map(|&(def, p, until)| json!({ "def": ai.name(def), "x": p.x, "z": p.z, "until": until }))
            .collect();
        let retry_spots_json: Vec<_> = self
            .retry_spot
            .iter()
            .map(|(&spot, &until)| json!({ "spot": spot, "until": until }))
            .collect();
        let resting_json: Vec<_> = self
            .rest_until
            .iter()
            .map(|(&unit_id, &until)| json!({ "unit_id": unit_id, "until": until }))
            .collect();
        let sightings_json: Vec<_> = world.sightings.iter().map(|p| [p.x, p.z]).collect();
        tracer.emit(
            frame,
            "snapshot",
            json!({
                "economy": {
                    "metal": econ.metal,
                    "energy": econ.energy,
                    "metal_income": econ.metal_income,
                    "energy_income": econ.energy_income,
                    "energy_usage": econ.energy_usage(),
                    "energy_capacity": econ.energy_capacity(),
                    "metal_capacity": econ.metal_capacity(),
                    "low_power": econ.low_power(),
                    "needs_power": econ.needs_power(advanced),
                    "workers_target": econ.workers(),
                    "tower_limit": econ.tower_limit(),
                    "converter_limit": econ.converter_limit(),
                    "force_limit": econ.force_limit(strategy.combat_target),
                },
                "strategy": {
                    "opening": format!("{:?}", self.opening),
                    "hostile_distance": self.hostile_distance.get(),
                    "tech_slope": strategy.tech_slope,
                    "military_pressure": self.pressure.level(),
                    "tech_score": self.tech_score,
                    "tech_approved": self.tech_approved,
                    "combat_target": strategy.combat_target,
                    "defense_target": strategy.defense_target,
                    "expansion_range": strategy.expansion_range,
                    "air_started": self.air_started,
                    "first_constructor_finished": self.first_constructor_finished,
                    "air_eval": self.last_air_eval,
                },
                "units": units_json,
                "work": work_json,
                "defense_pending": defense_pending_json,
                "defense_sites": self.last_defense_sites,
                "factory_exits": exits_json,
                "corridors": self
                    .corridors
                    .iter()
                    .map(|r| [r.min.x, r.min.z, r.max.x, r.max.z])
                    .collect::<Vec<_>>(),
                "cooldowns": {
                    "retry_sites": retry_sites_json,
                    "retry_spots": retry_spots_json,
                    "resting": resting_json,
                },
                "threats": self.assault.snapshot_threats(ai),
                "sightings": sightings_json,
                "enemy_economy": self.assault.snapshot_economy(ai),
                "forecast": self.assault.snapshot_forecast(),
                "squads": self.assault.snapshot_squads(ai, tracer),
            }),
        );
    }

    /// The engine may still report idle during the command handoff.
    /// Check our own pending orders and retry delays before reassigning.
    fn available(&self, ai: &Native, unit: Unit) -> bool {
        !self.work.contains_key(&unit.id)
            && !self.rest_until.contains_key(&unit.id)
            && ai.idle(unit)
    }
}

#[cfg(test)]
mod tests {
    use super::opening::optimize_route;
    use super::*;

    #[test]
    fn a_closer_enemy_applies_at_once_and_a_farther_one_waits() {
        let mut held = Held::new(f32::INFINITY, 0);
        plan_for_distance(&mut held, 2_000.0, 30);
        assert_eq!(held.get(), 2_000.0);
        plan_for_distance(&mut held, 1_200.0, 60);
        assert_eq!(held.get(), 1_200.0);
        plan_for_distance(&mut held, 3_000.0, 1_409);
        assert_eq!(held.get(), 1_200.0);
        plan_for_distance(&mut held, 1_300.0, 1_500);
        assert_eq!(held.get(), 1_200.0);
        plan_for_distance(&mut held, 3_000.0, 1_500);
        assert_eq!(held.get(), 3_000.0);
    }

    fn unit(id: UnitId, def: DefId, x: f32, ready: bool) -> Unit {
        Unit {
            id,
            def,
            point: Point { x, z: 0.0 },
            ready,
        }
    }

    fn work_at(issued: i32) -> Work {
        Work::new(
            Task::Solar,
            20,
            Point { x: 100.0, z: 0.0 },
            Point { x: 0.0, z: 0.0 },
            issued,
        )
    }

    #[test]
    fn only_a_structure_reported_for_this_builder_can_complete_its_work() {
        let world = World {
            economy: Economy::default(),
            enemy_air: None,
            dangers: Vec::new(),
            team: vec![
                unit(3, 20, 99.0, true),
                unit(4, 25, 100.0, true),
                unit(5, 20, 100.0, true),
            ],
            occupied: Vec::new(),
            visible: Vec::new(),
            hostiles: Vec::new(),
            sightings: Vec::new(),
        };
        let mut work = work_at(0);
        let builder = Some((unit(1, 99, 0.0, true), false));
        assert_eq!(work.resolve_target(&world, 30), None);
        assert_eq!(work.status(30, builder, None), WorkStatus::Active);
        work.created.extend([4, 5]);
        assert_eq!(work.resolve_target(&world, 60), Some(5));
        assert_eq!(
            work.status(60, builder, world.unit(5).map(|unit| (unit, 1.0))),
            WorkStatus::Complete(5)
        );
        work.lost_target = true;
        assert_eq!(
            work.status(90, builder, world.unit(5).map(|unit| (unit, 1.0))),
            WorkStatus::Interrupted("construction lost")
        );
    }

    #[test]
    fn a_busy_builder_recovers_from_failed_or_stalled_travel() {
        let builder = Some((unit(1, 99, 0.0, true), false));
        let mut work = work_at(0);
        assert_eq!(
            work.status(TRAVEL_STALL_FRAMES, builder, None),
            WorkStatus::Interrupted("travel stalled")
        );
        let mut work = work_at(0);
        work.move_failed = true;
        let moved = Some((unit(1, 99, 12.0, true), false));
        assert_eq!(
            work.status(ORDER_SETTLE_FRAMES, moved, None),
            WorkStatus::Active
        );
        work.move_failed = true;
        assert_eq!(
            work.status(2 * ORDER_SETTLE_FRAMES, moved, None),
            WorkStatus::Interrupted("movement failed")
        );
    }

    #[test]
    fn construction_progress_resets_the_longer_stall_timer() {
        let builder = Some((unit(1, 99, 0.0, true), false));
        let target = unit(5, 20, 100.0, false);
        let mut work = work_at(0);
        work.target = Some(target.id);
        assert_eq!(
            work.status(TRAVEL_STALL_FRAMES, builder, Some((target, 0.25))),
            WorkStatus::Active
        );
        let last_tick = TRAVEL_STALL_FRAMES + BUILD_STALL_FRAMES;
        assert_eq!(
            work.status(last_tick - 30, builder, Some((target, 0.25))),
            WorkStatus::Active
        );
        assert_eq!(
            work.status(last_tick, builder, Some((target, 0.25))),
            WorkStatus::Interrupted("construction stalled")
        );
    }

    #[test]
    fn route_reorders_mexes_and_power_without_breaking_opening_dependencies() {
        let tasks = [
            (Task::Mex(0), 80.0),
            (Task::Mex(1), 15.0),
            (Task::Solar, 90.0),
            (Task::Factory, 100.0),
            (Task::PowerWind, 200.0),
            (Task::PowerSolar, 130.0),
        ];
        let plan: Vec<_> = tasks
            .iter()
            .map(|&(task, x)| {
                Planned::new(
                    task,
                    1,
                    Site {
                        point: Point { x, z: 0.0 },
                        facing: 0,
                    },
                )
            })
            .collect();
        let points: Vec<_> = std::iter::once(0.0)
            .chain(tasks.iter().map(|&(_, x)| x))
            .collect();
        let costs: Vec<_> = points
            .iter()
            .map(|&from| points.iter().map(|&to| (from - to).abs()).collect())
            .collect();
        assert_eq!(
            optimize_route(&plan, &costs),
            (vec![1, 0, 2, 3, 5, 4], 400.0, 200.0)
        );
    }

    #[test]
    fn opening_builds_pairs_then_finishes_the_last_partial_pair() {
        let mut opening = Opening::Cover {
            since_solar: 0,
            made_solar: false,
        };
        for (spot, expected) in [
            (Some(0), Task::Mex(0)),
            (Some(1), Task::Mex(1)),
            (Some(2), Task::Solar),
            (Some(2), Task::Mex(2)),
            (None, Task::Solar),
            (None, Task::Factory),
        ] {
            assert_eq!(opening.next(spot), Some(expected));
            opening.completed(expected);
        }
        assert_eq!(opening, Opening::PlanPower);
        opening.set_power(2, 1);
        for expected in [Task::PowerWind, Task::PowerWind, Task::PowerSolar] {
            assert_eq!(opening.next(None), Some(expected));
            opening.completed(expected);
        }
        assert_eq!(opening.next(None), None);
        assert_eq!(opening, Opening::Done);
    }

    #[test]
    fn opening_without_deposits_still_builds_solar_first() {
        let mut opening = Opening::Cover {
            since_solar: 0,
            made_solar: false,
        };
        assert_eq!(opening.next(None), Some(Task::Solar));
        opening.completed(Task::Solar);
        assert_eq!(opening.next(None), Some(Task::Factory));
    }

    #[test]
    fn opening_power_prefers_wind_at_higher_average_speed() {
        for (speed, expected) in [
            (0.0, (0, 2)),
            (3.0, (0, 2)),
            (4.0, (1, 2)),
            (7.0, (2, 1)),
            (7.01, (3, 0)),
            (10.0, (3, 0)),
            (25.0, (4, 0)),
        ] {
            assert_eq!(Opening::power_batch(speed, true), expected);
        }
        assert_eq!(Opening::power_batch(8.0, false), (0, 0));
    }
}
