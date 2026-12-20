//! Connect target selection and squad tactics to the fog-limited Recoil callbacks.

use crate::assault_target::{
    AssaultTarget, EconomyAsset, Probe, TargetSearch, TargetSource, wider_search,
};
use crate::high_ground::{self, Strongpoint};
use crate::hysteresis::Held;
use crate::mission_model::MissionModel;
use crate::native::{CombatProfile, DefId, Native, Unit, UnitId};
use crate::navigation::{Navigation, RegionCache, Route};
use crate::squad::posture::Posture;
use crate::squad::{self, Combatant, Intent, Order, Raid, SquadMode};
use crate::strategy::{Cluster, Deposit, EnemyStartBox, Point};
use crate::terrain::Terrain;
use crate::threat::{Detour, Layer, ThreatMap, Traveller};
use crate::trace::{OrderRecord, Tracer};
use std::collections::{BTreeMap, BTreeSet};

mod engagement;
mod focus;
mod mission;
mod telemetry;

use engagement::{Engagement, Inputs};
use focus::{Focus, retarget};
use mission::{Commitment, ProtectedAsset};

pub const MICRO_INTERVAL: i32 = 10;
const TARGET_INTERVAL: i32 = 90;
const REMEMBER_FOR: i32 = 30 * 60 * 10;
const REMEMBER_MOBILE_FOR: i32 = 45;
const REMEMBER_TURRET_FOR: i32 = 300;
const SQUAD_SIZE: usize = 8;
const ASSEMBLE_FOR: i32 = 600;
const JOIN_RANGE: f32 = 820.0;
const CONTACT_RANGE: f32 = 1_400.0;
/// Assumed hit points for a unit whose health the engine will not report.
const UNKNOWN_HEALTH: f32 = 400.0;
/// Within weapon range plus this of its goal, a squad no longer detours.
const ENGAGE_MARGIN: f32 = 300.0;

pub struct AssaultMap<'a> {
    pub terrain: Option<&'a Terrain>,
    pub mission_model: &'a MissionModel,
    pub home: Point,
    /// A reference ground structure for distinguishing air-only units.
    pub extractor: DefId,
    pub clusters: &'a [Cluster],
    pub deposits: &'a [Deposit],
    pub strongpoints: &'a [Strongpoint],
}

#[derive(Clone, Copy)]
struct Memory {
    asset: EconomyAsset,
    def: DefId,
    value: f32,
    seen: i32,
}

#[derive(Clone, Copy)]
struct Mission {
    target: AssaultTarget,
    approach_from: Point,
}

struct Squad {
    id: u32,
    def: DefId,
    members: Vec<UnitId>,
    depart_at: i32,
    mission: Option<Held<Mission>>,
    /// The enemy being intercepted, if any.
    focus: Option<Held<UnitId>>,
    engagement: Engagement,
    route: Option<Route>,
    detour: Option<Detour>,
    last_mode: SquadMode,
    last_waypoint: Option<Point>,
    last_decision: Option<u64>,
}

impl Squad {
    fn mission(&self) -> Option<Mission> {
        self.mission.map(|held| held.get())
    }
}

#[derive(Clone, Copy)]
struct Contact {
    unit: Unit,
    profile: CombatProfile,
    airborne: bool,
    commander: bool,
    worker: bool,
    extractor: bool,
    threatening_field: bool,
    speed: f32,
    health: f32,
}

#[derive(Clone, Copy)]
struct Threat {
    contact: Contact,
    seen: i32,
    stationary: bool,
}

pub struct Assault {
    starts: Vec<EnemyStartBox>,
    expected: Vec<Point>,
    sectors: Vec<Point>,
    economy: BTreeMap<UnitId, Memory>,
    threats: BTreeMap<UnitId, Threat>,
    /// Where enemy firepower is heading. `threats` holds what is there now.
    threat_map: ThreatMap,
    base_known: bool,
    scouted: BTreeSet<Probe>,
    squads: Vec<Squad>,
    membership: BTreeSet<UnitId>,
    recruitable: BTreeMap<DefId, bool>,
    navigation: RegionCache,
    issued: BTreeMap<UnitId, (Order, i32)>,
    force: Vec<Point>,
    /// Things to station a squad by: our extractors and mobile builders, then
    /// strongpoints in front of them (which have no unit). Rebuilt on each
    /// team update.
    assets_to_screen: Vec<ProtectedAsset>,
    next_squad: u32,
    next_survey: i32,
}

impl Assault {
    /// Initialize one team's scouting memory. Sector probes depend only on
    /// the public map snapshot and are computed once, before units spawn.
    pub fn new(
        starts: Vec<EnemyStartBox>,
        expected: Vec<Point>,
        home: Point,
        size: Point,
        deposits: &[Deposit],
    ) -> Self {
        Self {
            starts,
            expected,
            sectors: wider_search(home, size, deposits),
            economy: BTreeMap::new(),
            threats: BTreeMap::new(),
            threat_map: ThreatMap::default(),
            base_known: false,
            scouted: BTreeSet::new(),
            squads: Vec::new(),
            membership: BTreeSet::new(),
            recruitable: BTreeMap::new(),
            navigation: RegionCache::default(),
            issued: BTreeMap::new(),
            force: Vec::new(),
            assets_to_screen: Vec::new(),
            next_squad: 0,
            next_survey: 0,
        }
    }

    /// Between economic updates, skip native observations until at least
    /// one squad exists to act on them.
    pub fn has_squads(&self) -> bool {
        !self.squads.is_empty()
    }

    /// Drop orders together with membership so a recycled unit ID cannot inherit
    /// its predecessor's mission.
    pub fn remove_member(&mut self, unit: UnitId) {
        if self.membership.remove(&unit) {
            for squad in &mut self.squads {
                squad.members.retain(|&member| member != unit);
            }
            self.squads.retain(|squad| !squad.members.is_empty());
        }
        self.issued.remove(&unit);
    }

    /// Discard a confirmed casualty and expedite retargeting if it was an
    /// economic objective.
    pub fn remove_enemy(&mut self, unit: UnitId) {
        self.threats.remove(&unit);
        self.threat_map.forget(unit);
        for squad in &mut self.squads {
            // Recoil reuses IDs, so a later unit must not inherit the chase.
            if squad.focus.is_some_and(|focus| focus.get() == unit) {
                squad.focus = None;
            }
        }
        if self.economy.remove(&unit).is_some() {
            self.next_survey = 0;
        }
    }

    pub fn move_failed(&mut self, unit: UnitId) {
        self.issued.remove(&unit);
    }

    /// Form groups of compatible units. New arrivals join the nearest
    /// same-type group only if they are close to every existing member.
    fn recruit(&mut self, ai: &Native, team: &[Unit], frame: i32) {
        let ready: BTreeMap<_, _> = team
            .iter()
            .filter(|unit| unit.ready)
            .map(|unit| (unit.id, unit))
            .collect();
        self.squads.retain_mut(|squad| {
            squad
                .members
                .retain(|id| ready.get(id).is_some_and(|unit| unit.def == squad.def));
            !squad.members.is_empty()
        });
        // Linear traversal replaces a search through all squads for each
        // previously recruited unit. Rebuild after transfers or losses.
        self.membership.clear();
        self.membership
            .extend(self.squads.iter().flat_map(|s| s.members.iter().copied()));
        self.issued.retain(|id, _| self.membership.contains(id));
        for &unit in team {
            if !unit.ready || self.membership.contains(&unit.id) {
                continue;
            }
            if !*self.recruitable.entry(unit.def).or_insert_with(|| {
                ai.speed(unit.def) > 0.0
                    && ai.build_options(unit.def).is_empty()
                    && ai.combat_profile(unit.def).dps > 0.0
            }) {
                continue;
            }
            // Let a factory's existing rally order get new units out first.
            if !ai.idle(unit) {
                continue;
            }
            if let Some(squad) = self
                .squads
                .iter_mut()
                .filter(|squad| squad.def == unit.def && squad.members.len() < SQUAD_SIZE)
                .filter_map(|squad| {
                    let distance = squad
                        .members
                        .iter()
                        .filter_map(|id| ready.get(id))
                        .map(|member| unit.point.distance(member.point))
                        .fold(f32::NEG_INFINITY, f32::max);
                    (distance <= JOIN_RANGE).then_some((squad, distance))
                })
                .min_by(|a, b| a.1.total_cmp(&b.1))
                .map(|(squad, _)| squad)
            {
                squad.members.push(unit.id);
                squad.depart_at = frame;
                self.next_survey = 0;
            } else {
                self.next_squad += 1;
                self.squads.push(Squad {
                    id: self.next_squad,
                    def: unit.def,
                    members: vec![unit.id],
                    depart_at: frame + ASSEMBLE_FOR,
                    mission: None,
                    focus: None,
                    engagement: Engagement::new(frame),
                    route: None,
                    detour: None,
                    last_mode: SquadMode::Idle,
                    last_waypoint: None,
                    last_decision: None,
                });
                self.next_survey = 0;
            }
            self.membership.insert(unit.id);
        }
        self.assets_to_screen.clear();
        self.assets_to_screen
            .extend(team.iter().filter_map(|&unit| {
                let extract = ai.is_extractor(unit.def);
                if !extract && !ai.mobile_builder(unit.def) {
                    return None;
                }
                let cost = ai.cost(unit.def, ai.metal).max(0.0);
                Some(ProtectedAsset {
                    unit: Some(unit.id),
                    point: unit.point,
                    value: (if extract { 0.45 } else { 0.22 }) + 0.45 * cost / (160.0 + cost),
                })
            }));
        self.force.clear();
        self.force.extend(
            team.iter()
                .filter(|u| self.membership.contains(&u.id))
                .map(|u| u.point),
        );
    }

    /// Offer ground in front of our assets as something to screen too, so the
    /// enemy is denied it.
    fn screen_strongpoints(&mut self, strongpoints: &[Strongpoint]) {
        let held: Vec<_> = self
            .assets_to_screen
            .iter()
            .map(|asset| (asset.point, asset.value))
            .collect();
        for &strongpoint in strongpoints {
            let value = high_ground::guard_value(strongpoint, held.iter().copied(), &self.expected);
            if let Some(value) = value {
                self.assets_to_screen.push(ProtectedAsset {
                    unit: None,
                    point: strongpoint.point,
                    value,
                });
            }
        }
    }

    /// Remember static production and resource value at last sighting.
    /// Several nearby structures or a factory confirm the enemy base.
    fn observe_economy(
        &mut self,
        ai: &Native,
        deposits: &[Deposit],
        visible: &[Contact],
        frame: i32,
    ) {
        let mut new_assets = Vec::new();
        for contact in visible {
            let unit = contact.unit;
            let established = self
                .economy
                .get(&unit.id)
                .filter(|entry| entry.def == unit.def && entry.asset.point == unit.point);
            let value = established.map_or_else(
                || {
                    let deposit = ai
                        .is_extractor(unit.def)
                        .then(|| {
                            let radius = ai.extractor_radius().max(32.0);
                            crate::strategy::nearest_deposit(deposits, unit.point, radius)
                                .map(|index| deposits[index].income)
                        })
                        .flatten();
                    ai.economy_value_at(unit.def, deposit)
                },
                |entry| entry.value,
            );
            if value <= 0.0 {
                continue;
            }
            let entered = !self.economy.contains_key(&unit.id);
            self.economy.insert(
                unit.id,
                Memory {
                    asset: EconomyAsset {
                        unit: unit.id,
                        point: unit.point,
                        value: value * if unit.ready { 1.0 } else { 0.5 },
                    },
                    def: unit.def,
                    value,
                    seen: frame,
                },
            );
            self.base_known |= ai.is_factory(unit.def);
            if entered {
                new_assets.push(unit.point);
            }
        }
        // Several nearby structures, including a non-extractor, identify a
        // developed site. An isolated mex doesn't give away the base.
        if !self.base_known {
            self.base_known = new_assets.into_iter().any(|point| {
                let mut count = 0;
                let mut has_support = false;
                for nearby in self
                    .economy
                    .values()
                    .filter(|entry| entry.asset.point.distance(point) < 480.0)
                {
                    count += 1;
                    has_support |= !ai.is_extractor(nearby.def);
                }
                count >= 3 && has_support
            });
        }
    }

    /// Remove stale sightings only with positive evidence of an empty
    /// site or an expired memory. Seeing a probe completes the scout task.
    /// Structures found there remain available as raid targets.
    fn survey_targets(&mut self, ai: &Native, frame: i32) {
        let sight = ai.line_of_sight();
        self.economy.retain(|_, entry| {
            frame - entry.seen < REMEMBER_FOR
                && (entry.seen == frame
                    || ai.elevation(entry.asset.point) < 0.0
                    || sight
                        .as_ref()
                        .is_none_or(|los| !los.contains(entry.asset.point)))
        });
        self.threats.retain(|_, threat| {
            let point = threat.contact.unit.point;
            threat.seen == frame
                || !threat.stationary
                || ai.elevation(point) < 0.0
                || sight.as_ref().is_none_or(|los| !los.contains(point))
        });
        for squad in &self.squads {
            let Some(Mission {
                target:
                    AssaultTarget {
                        point,
                        probe: Some(probe),
                        ..
                    },
                ..
            }) = squad.mission()
            else {
                continue;
            };
            if sight.as_ref().is_some_and(|los| los.contains(point)) && self.scouted.insert(probe) {
                ai.log(&format!(
                    "scout checked {probe:?} at=({:.0},{:.0})",
                    point.x, point.z
                ));
            }
        }
    }

    /// Share one contact list across all squads. Mobile sightings expire
    /// quickly. Stationary threats persist until scouted or timed out.
    fn observe_contacts(&mut self, ai: &Native, observed: &[Unit], frame: i32) -> Vec<Contact> {
        let visible: Vec<_> = observed
            .iter()
            .copied()
            .map(|unit| {
                let profile = ai.combat_profile(unit.def);
                let speed = ai.speed(unit.def);
                // Only our units count as economy, not strongpoints.
                let threatening_field = profile.dps > 0.0
                    && speed > 0.0
                    && threatens_field(
                        unit.point,
                        profile.range,
                        self.assets_to_screen
                            .iter()
                            .filter(|asset| asset.unit.is_some())
                            .map(|asset| asset.point),
                    );
                Contact {
                    unit,
                    profile,
                    airborne: ai.flies(unit.def),
                    commander: ai.is_commander(unit.def),
                    worker: ai.mobile_builder(unit.def),
                    extractor: ai.is_extractor(unit.def),
                    threatening_field,
                    speed,
                    health: ai.health(unit.id).unwrap_or(UNKNOWN_HEALTH),
                }
            })
            .collect();
        for &contact in visible.iter().filter(|contact| contact.profile.dps > 0.0) {
            let threat = self
                .threats
                .entry(contact.unit.id)
                .or_insert_with(|| Threat {
                    contact,
                    seen: frame,
                    stationary: ai.speed(contact.unit.def) <= 0.0,
                });
            threat.contact = contact;
            threat.seen = frame;
        }
        self.threats.retain(|_, threat| {
            let limit = if threat.stationary {
                REMEMBER_TURRET_FOR
            } else {
                REMEMBER_MOBILE_FOR
            };
            frame - threat.seen <= limit
        });
        visible
    }

    /// Reconcile membership once per second. On intermediate updates only
    /// refresh observations and local orders. Expensive strategic retargeting
    /// runs every three seconds or as soon as new information warrants it.
    pub fn update(
        &mut self,
        ai: &Native,
        map: AssaultMap<'_>,
        team: Option<&[Unit]>,
        observed: &[Unit],
        frame: i32,
        tracer: &mut Tracer,
    ) {
        if let Some(team) = team {
            self.recruit(ai, team, frame);
            self.screen_strongpoints(map.strongpoints);
        }
        // Economic sightings made by a commander or a turret still matter
        // if the first combat unit is under construction.
        if self.squads.is_empty() && team.is_none() {
            return;
        }
        let visible = self.observe_contacts(ai, observed, frame);
        let knew_base = self.base_known;
        self.observe_economy(ai, map.deposits, &visible, frame);
        let armed = visible
            .iter()
            .filter(|contact| contact.profile.dps > 0.0 && contact.unit.ready)
            .map(|contact| contact.unit);
        self.threat_map.observe(ai, armed, frame);
        self.threat_map.refresh(ai, map.terrain, frame);
        if self.squads.is_empty() {
            return;
        }
        let refresh = frame >= self.next_survey || knew_base != self.base_known;
        let assets: Vec<_> = if refresh {
            self.next_survey = frame + TARGET_INTERVAL;
            self.survey_targets(ai, frame);
            self.economy.values().map(|entry| entry.asset).collect()
        } else {
            Vec::new()
        };
        // Borrow the read-only observations separately from mutable squad
        // routes and issued orders. This avoids cloning either memory map.
        let map_size = ai.map_size();
        let rosters: Vec<Vec<Combatant>> = self
            .squads
            .iter()
            .map(|squad| roster(ai, squad, map_size))
            .collect();
        let anchors: Vec<_> = rosters.iter().map(squad::center).collect();
        let postures: Vec<_> = self
            .squads
            .iter()
            .map(|squad| squad.engagement.posture())
            .collect();
        for squad in &self.squads {
            self.threat_map.prepare(ai, map.terrain, squad.def);
        }
        let battle = Battle {
            ai,
            threat_map: &self.threat_map,
            visible: &visible,
            threats: &self.threats,
            economy: &self.economy,
            frame,
        };
        // Count commitments from both sides of the iteration cursor. A squad
        // releases only its own assignment while comparing replacements.
        let mut commitments: BTreeMap<_, _> = if refresh {
            self.squads
                .iter()
                .filter_map(|squad| {
                    let target = squad.mission()?.target;
                    let power = squad.members.len() as f32 * ai.combat_profile(squad.def).dps;
                    Some((squad.id, Commitment { target, power }))
                })
                .collect()
        } else {
            BTreeMap::new()
        };
        // Anti-air escorts add nothing to a fight on the ground.
        let escorts: Vec<_> = self
            .squads
            .iter()
            .map(|squad| battle.air_cover(squad.def, map.extractor))
            .collect();
        let mut attempted_search = false;
        let mut search_available = false;
        for (index, squad) in self.squads.iter_mut().enumerate() {
            let profile = ai.combat_profile(squad.def);
            let mut members = rosters[index].clone();
            let Some(origin) = anchors[index] else {
                continue;
            };
            if escorts[index] {
                squad.last_mode = SquadMode::Pincer;
                let orders =
                    battle.intercept(squad.def, &members, origin, map.home, &mut squad.focus);
                issue_all(
                    ai,
                    &mut self.issued,
                    orders,
                    frame,
                    squad,
                    "AirCover",
                    tracer,
                );
                continue;
            }
            let navigation = self
                .navigation
                .at(ai, map.terrain, squad.def, members[0].point);
            if refresh && frame >= squad.depart_at {
                let search = TargetSearch {
                    starts: &self.starts,
                    expected: &self.expected,
                    clusters: map.clusters,
                    deposits: map.deposits,
                    origin,
                    scouted: &self.scouted,
                    active: squad.mission().and_then(|mission| mission.target.probe),
                };
                commitments.remove(&squad.id);
                let power = members.len() as f32 * profile.dps;
                attempted_search = true;
                search_available |= battle.choose_mission(
                    squad,
                    search,
                    &assets,
                    &self.sectors,
                    &navigation,
                    profile.range,
                    power,
                    map.home,
                    &self.assets_to_screen,
                    &commitments,
                    map.mission_model,
                    tracer,
                );
                if let Some(mission) = squad.mission() {
                    commitments.insert(
                        squad.id,
                        Commitment {
                            target: mission.target,
                            power,
                        },
                    );
                }
            }
            let screened = squad
                .mission()
                .filter(|mission| mission.target.source == TargetSource::Screen);
            let interception = match screened {
                Some(mission) => priority_raid(
                    ai,
                    &visible,
                    &self.force,
                    squad.def,
                    origin,
                    mission.target.point,
                    &mut squad.focus,
                    frame,
                ),
                None => {
                    squad.focus = None;
                    None
                }
            };
            let power = members.len() as f32 * profile.dps;
            let raid = interception
                .or_else(|| battle.mission_raid(squad, origin, &navigation, profile.range, power));
            squad.last_waypoint = raid.and_then(|r| r.waypoint.or(Some(r.point)));
            let enemies = battle.nearby_threats(squad.def, origin);
            battle.adjust_ranges(squad.def, &mut members, &enemies, raid, origin);
            let friends: Vec<_> = (0..rosters.len())
                .filter(|&other| other != index && !escorts[other])
                .filter(|&other| postures[other] != Posture::Withdraw)
                .flat_map(|other| rosters[other].iter().copied())
                .collect();
            let fallbacks: Vec<_> = anchors
                .iter()
                .enumerate()
                .filter(|&(other, _)| other != index)
                .filter_map(|(_, &anchor)| anchor.filter(|&point| navigation.can_move(point)))
                .collect();
            let rally = engagement::rally_point(origin, &enemies, &fallbacks, map.home);
            let assessment = squad.engagement.update(&Inputs {
                members: &members,
                enemies: &enemies,
                friends: &friends,
                goal: raid.map(|raid| raid.point),
                rally,
                frame,
            });
            let posture = squad.engagement.posture();
            if assessment.change.switched() {
                if posture == Posture::Withdraw {
                    // Look for something else to do at once.
                    self.next_survey = 0;
                }
                ai.log(&format!(
                    "squad {} posture {posture:?} ({}) enemy_ratio={:.2} escape={}",
                    squad.id, assessment.reason, assessment.ratio, assessment.escape,
                ));
            }
            let (orders, mode) = squad::orders(
                &members,
                &enemies,
                raid,
                Intent { posture, rally },
                map_size,
                frame,
                |_, point| navigation.can_move(point),
            );
            squad.last_mode = mode;
            let task_label = if interception.is_some() {
                "PriorityRaid"
            } else {
                mode.order_label()
            };
            issue_all(
                ai,
                &mut self.issued,
                orders,
                frame,
                squad,
                task_label,
                tracer,
            );
        }
        // Empty once does not mean empty forever. Only restart after all
        // active squads have exhausted their reachable searches. Preserve
        // the checked set while even one squad is still investigating.
        if attempted_search
            && !search_available
            && !self.scouted.is_empty()
            && self.squads.iter().all(|s| {
                s.mission().is_none_or(|m| {
                    matches!(
                        m.target.source,
                        TargetSource::Screen | TargetSource::Regroup
                    )
                })
            })
        {
            self.scouted.clear();
            ai.log("all reachable probes exhausted, starting a new search");
        }
    }
}

/// Short-lived, shared view of observations. This holds references to the
/// current frame's data, so no sighting can outlive the update by accident.
struct Battle<'a> {
    ai: &'a Native,
    threat_map: &'a ThreatMap,
    visible: &'a [Contact],
    threats: &'a BTreeMap<UnitId, Threat>,
    economy: &'a BTreeMap<UnitId, Memory>,
    frame: i32,
}

impl Battle<'_> {
    /// A fighter or anti-air escort cannot raid land structures. Ships
    /// can also fail the land test, so leave naval movement to the fleet.
    fn air_cover(&self, def: DefId, extractor: DefId) -> bool {
        self.ai.combat_profile_against(def, extractor).dps == 0.0 && !self.ai.ship(def)
    }

    /// Chase one visible aircraft, preferring those near home. Idle
    /// interceptors return home instead of flying into fog after an airborne
    /// contact disappears.
    fn intercept(
        &self,
        def: DefId,
        members: &[Combatant],
        origin: Point,
        home: Point,
        focus: &mut Option<Held<UnitId>>,
    ) -> Vec<Order> {
        let candidates: Vec<_> = self
            .visible
            .iter()
            .filter(|c| c.airborne && self.ai.combat_profile_against(def, c.unit.def).dps > 0.0)
            .map(|c| Focus {
                unit: c.unit.id,
                tier: u8::from(home.distance(c.unit.point) < 600.0),
                distance: origin.distance(c.unit.point),
            })
            .collect();
        let target = retarget(focus, &candidates, self.frame);
        members
            .iter()
            .filter_map(|member| {
                if let Some(target) = target {
                    Some(Order::Attack {
                        unit: member.id,
                        target: target.unit,
                    })
                } else {
                    (member.point.distance(home) > 550.0).then_some(Order::Fight {
                        unit: member.id,
                        point: home,
                    })
                }
            })
            .collect()
    }

    /// Navigate toward the remembered site. Only an actively visible
    /// target can receive an attack-by-ID order. A single unit leaves routing to
    /// the engine's pathfinder; a formation shares a terrain route.
    fn mission_raid(
        &self,
        squad: &mut Squad,
        origin: Point,
        navigation: &Navigation<'_>,
        range: f32,
        power: f32,
    ) -> Option<Raid> {
        let mission = squad.mission()?;
        let target = mission.target;
        // A screen mission's unit is our own, not an entry in enemy economy.
        let known = target
            .unit
            .filter(|_| target.source == TargetSource::KnownEconomy)
            .and_then(|id| self.economy.get(&id));
        let weapon = known.map(|entry| self.ai.combat_profile_against(squad.def, entry.def));
        let specific = target.source == TargetSource::KnownEconomy
            && weapon.is_some_and(|profile| profile.dps > 0.0);
        let range = weapon
            .filter(|profile| profile.dps > 0.0)
            .map_or(range, |profile| profile.range);
        let exact = target
            .unit
            .filter(|id| specific && self.visible.iter().any(|contact| contact.unit.id == *id));
        let approach = navigation.approach(target.point, range * 0.75)?;
        // Head for a safer waypoint first if the direct way is threatened.
        let traveller = Traveller {
            layer: Layer::of(self.ai, squad.def),
            power,
            engage: range + ENGAGE_MARGIN,
        };
        let detour = self
            .threat_map
            .detour(
                self.ai,
                squad.def,
                traveller,
                origin,
                approach,
                &mut squad.detour,
            )
            .and_then(|point| navigation.approach(point, 256.0));
        // A detour already leads over passable ground. Only the direct way gets
        // a terrain route: routing to a moving detour point would search the
        // whole map again each time it moved.
        let waypoint = detour.or_else(|| {
            let turn = (squad.members.len() > 1)
                .then(|| navigation.guide(origin, approach, &mut squad.route))
                .flatten();
            turn.or_else(|| (approach != target.point).then_some(approach))
        });
        Some(Raid {
            point: target.point,
            target: exact,
            specific,
            approach_from: mission.approach_from,
            waypoint,
        })
    }

    /// Include only enemies with a usable attack against this unit type.
    /// A nearby aircraft that cannot hurt ships should not repel a fleet.
    fn nearby_threats(&self, def: DefId, origin: Point) -> Vec<Combatant> {
        let mut enemies = Vec::new();
        for Threat { contact, seen, .. } in self.threats.values() {
            let enemy = contact.unit;
            if enemy.point.distance(origin) > CONTACT_RANGE + contact.profile.range {
                continue;
            }
            let weapon = self.ai.combat_profile_against(enemy.def, def);
            if weapon.dps > 0.0 {
                enemies.push(Combatant {
                    visible: *seen == self.frame,
                    speed: contact.speed,
                    health: contact.health,
                    targetable: self.ai.combat_profile_against(def, enemy.def).dps > 0.0,
                    ..combatant(enemy.id, enemy.point, weapon)
                });
            }
        }
        enemies
    }

    /// Use the range against the actual duel target. A scout's anti-air
    /// range, for instance, can be much longer than its surface range.
    fn adjust_ranges(
        &self,
        attacker: DefId,
        members: &mut [Combatant],
        enemies: &[Combatant],
        raid: Option<Raid>,
        origin: Point,
    ) {
        // Match our usable range to the raid victim or nearest threat.
        let dueling = raid
            .filter(|raid| {
                raid.specific
                    && origin.distance(raid.point) <= squad::raid_distance(members[0].range)
            })
            .and_then(|raid| raid.target)
            .or_else(|| {
                enemies
                    .iter()
                    .min_by(|a, b| {
                        a.point
                            .distance(origin)
                            .total_cmp(&b.point.distance(origin))
                    })
                    .map(|enemy| enemy.id)
            });
        if let Some(def) = dueling.and_then(|id| {
            self.threats
                .get(&id)
                .map(|threat| threat.contact.unit.def)
                .or_else(|| {
                    self.visible
                        .iter()
                        .find(|c| c.unit.id == id)
                        .map(|c| c.unit.def)
                })
        }) {
            let weapon = self.ai.combat_profile_against(attacker, def);
            for member in members {
                *member = Combatant {
                    speed: member.speed,
                    health: member.health,
                    ..combatant(member.id, member.point, weapon)
                };
            }
        }
    }
}

/// A mobile enemy approaching a constructor or extractor (not a bare
/// strongpoint) should draw
/// nearby defenders even outside the home circle. An upper bound keeps
/// unusual long-range profiles from distracting the entire army.
fn threatens_field(enemy: Point, range: f32, fields: impl IntoIterator<Item = Point>) -> bool {
    let radius = (range + 180.0).clamp(360.0, 650.0);
    fields
        .into_iter()
        .any(|point| point.distance(enemy) <= radius)
}

/// Briefly interrupt the long-range objective for a specific visible raid.
/// Prioritize a vulnerable commander, then intruders near the economy and
/// finally exposed workers. The squad stays on the contact it is chasing
/// unless a much closer or more urgent one appears. Losing sight immediately
/// removes the opportunity to attack by ID.
#[allow(clippy::too_many_arguments)]
fn priority_raid(
    ai: &Native,
    visible: &[Contact],
    force: &[Point],
    def: DefId,
    origin: Point,
    home: Point,
    focus: &mut Option<Held<UnitId>>,
    frame: i32,
) -> Option<Raid> {
    let chased = focus.map(|focus| focus.get());
    let candidates: Vec<_> = visible
        .iter()
        .filter_map(|contact| {
            let enemy = contact.unit;
            let distance = origin.distance(enemy.point);
            // Let the current quarry be 20% farther off than a new contact may be.
            let leash = if chased == Some(enemy.id) { 1.2 } else { 1.0 };
            if distance > 950.0 * leash
                || !enemy.ready
                || contact.airborne
                || ai.combat_profile_against(def, enemy.def).dps <= 0.0
            {
                return None;
            }
            let at_home = home.distance(enemy.point) < 720.0;
            let tier = if contact.commander {
                let support = force
                    .iter()
                    .filter(|p| p.distance(enemy.point) < 800.0)
                    .take(5)
                    .count();
                if !commit_to_commander(support, ai.health_fraction(enemy.id), at_home) {
                    return None;
                }
                3
            } else if at_home
                && (contact.threatening_field
                    || (contact.profile.dps > 0.0 && ai.speed(enemy.def) > 0.0))
            {
                2
            } else if (contact.worker || contact.extractor) && distance <= 620.0 * leash {
                1
            } else {
                return None;
            };
            Some(Focus {
                unit: enemy.id,
                tier,
                distance,
            })
        })
        .collect();
    let chosen = retarget(focus, &candidates, frame)?;
    let target = visible
        .iter()
        .find(|contact| contact.unit.id == chosen.unit)?;
    Some(Raid {
        point: target.unit.point,
        target: Some(target.unit.id),
        specific: true,
        approach_from: origin,
        waypoint: None,
    })
}

/// Lone scouts preserve their distance from a healthy commander. The
/// required support drops when defending home or facing a damaged target.
fn commit_to_commander(support: usize, health: f32, at_home: bool) -> bool {
    health <= 0.25 || support >= if at_home || health < 0.55 { 3 } else { 5 }
}

/// A visible, stationary stand-in. Callers override what they know better.
fn combatant(id: UnitId, point: Point, weapon: CombatProfile) -> Combatant {
    Combatant {
        id,
        point,
        range: weapon.range,
        dps: weapon.dps,
        laser_dps: weapon.laser_dps,
        visible: true,
        speed: 0.0,
        health: UNKNOWN_HEALTH,
        targetable: true,
    }
}

/// The squad's members that are on the map, as the tactical planner sees them.
fn roster(ai: &Native, squad: &Squad, map_size: Point) -> Vec<Combatant> {
    let profile = ai.combat_profile(squad.def);
    let speed = ai.speed(squad.def);
    squad
        .members
        .iter()
        .filter_map(|&id| {
            let point = ai.point(id);
            point.on_map(map_size).then(|| Combatant {
                speed,
                health: ai.health(id).unwrap_or(UNKNOWN_HEALTH),
                ..combatant(id, point, profile)
            })
        })
        .collect()
}

/// Send one squad's orders, labelled for the trace with what they are for.
fn issue_all(
    ai: &Native,
    issued: &mut BTreeMap<UnitId, (Order, i32)>,
    orders: Vec<Order>,
    frame: i32,
    squad: &Squad,
    task_label: &str,
    tracer: &mut Tracer,
) {
    for order in orders {
        issue(
            ai,
            issued,
            order,
            frame,
            squad.id,
            squad.def,
            squad.last_decision,
            task_label,
            tracer,
        );
    }
}

/// Suppress repeated commands while Recoil still has the equivalent order queued.
/// Failed submissions do not enter the cache.
#[allow(clippy::too_many_arguments)]
fn issue(
    ai: &Native,
    issued: &mut BTreeMap<UnitId, (Order, i32)>,
    order: Order,
    frame: i32,
    squad_id: u32,
    squad_def: DefId,
    decision_id: Option<u64>,
    task_label: &str,
    tracer: &mut Tracer,
) {
    let unit = match order {
        Order::Move { unit, .. } | Order::Fight { unit, .. } | Order::Attack { unit, .. } => unit,
    };
    if issued.get(&unit).is_some_and(|&(previous, when)| {
        equivalent(previous, order) && (frame - when < 60 || ai.command_count(unit) > 0)
    }) {
        return;
    }
    let accepted = match order {
        Order::Move { point, .. } => ai.move_to(unit, point),
        Order::Fight { point, .. } => ai.fight_to(unit, point),
        Order::Attack { target, .. } => ai.attack(unit, target),
    };
    if accepted {
        issued.insert(unit, (order, frame));
        if tracer.enabled() {
            let order_id = tracer.next_order_id();
            let (order_type, pos, target_unit) = match order {
                Order::Move { point, .. } => ("move", Some([point.x, point.z]), None),
                Order::Fight { point, .. } => ("fight", Some([point.x, point.z]), None),
                Order::Attack { target, .. } => ("attack", None, Some(target)),
            };
            tracer.order(
                frame,
                OrderRecord {
                    order_id,
                    decision_id,
                    unit_id: unit,
                    unit_key: tracer.unit_key(unit),
                    def_name: ai.name(squad_def),
                    order_type,
                    task: format!("{task_label}(squad={squad_id})"),
                    target_def: None,
                    target_unit,
                    pos,
                    facing: None,
                },
            );
        }
    }
}

/// Allow small waypoint jitter. Exact unit targets must still agree.
fn equivalent(a: Order, b: Order) -> bool {
    match (a, b) {
        (Order::Move { point: a, .. }, Order::Move { point: b, .. })
        | (Order::Fight { point: a, .. }, Order::Fight { point: b, .. }) => a.distance(b) < 20.0,
        (Order::Attack { target: a, .. }, Order::Attack { target: b, .. }) => a == b,
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn isolated_workers_get_local_protection_without_map_wide_recall() {
        let field = [Point {
            x: 2_000.0,
            z: 3_000.0,
        }];
        let contact = |x| Point { x, z: 3_000.0 };
        assert!(threatens_field(contact(2400.0), 250.0, field));
        assert!(!threatens_field(contact(2500.0), 250.0, field));
        assert!(!threatens_field(contact(2900.0), 2000.0, field));
        assert!(!threatens_field(contact(2000.0), 400.0, []));
    }

    #[test]
    fn healthy_commander_demands_support_but_an_exposed_one_is_a_priority() {
        assert!(!commit_to_commander(1, 1.0, true));
        assert!(commit_to_commander(3, 1.0, true));
        assert!(!commit_to_commander(3, 1.0, false));
        assert!(commit_to_commander(5, 1.0, false));
        assert!(commit_to_commander(1, 0.20, false));
    }
}
