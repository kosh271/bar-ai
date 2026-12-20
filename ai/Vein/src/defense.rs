//! Evaluate defended sites, then fit and price the selected formations.

use crate::chokepoint::Chokepoint;
use crate::defense_layout::{Role, TEMPLATES, Template};
use crate::defense_model::{
    DEFENSE_FEATURE_NAMES, DefenseFeatures, DefenseModels, TEMPLATE_FEATURE_NAMES, TemplateFeatures,
};
use crate::economy::Economy;
use crate::factory::FactoryKind;
use crate::high_ground::{self, Firing, Siting, Strongpoint};
use crate::native::{DefId, Native, Site, Unit};
use crate::navigation::Navigation;
use crate::placement::Rect;
use crate::strategy::{Cluster, Deposit, Point};
use crate::terrain::{Movement, Terrain};
use crate::trace::{PerceptronCandidate, PerceptronEval, SiteSnapshot};
use serde_json::{Value, json};

const PLAN_RANGE: f32 = 1_200.0;
/// Template span given to a fortified hilltop or passage.
const STRONGPOINT_SPAN: f32 = 120.0;
/// Best-scoring spots offered to the engine per tower before giving up.
const SITE_ATTEMPTS: usize = 8;

#[derive(Clone, Copy)]
struct Resources {
    metal: f32,
    energy: f32,
}

impl Resources {
    fn cost(ai: &Native, def: DefId) -> Self {
        Self {
            metal: ai.cost(def, ai.metal),
            energy: ai.cost(def, ai.energy),
        }
    }

    fn remaining(self, cost: Self) -> Self {
        Self {
            metal: self.metal - cost.metal,
            energy: self.energy - cost.energy,
        }
    }

    fn available(self) -> bool {
        self.metal >= 0.0 && self.energy >= 0.0
    }

    fn equivalent(self) -> f32 {
        self.metal + self.energy / 60.0
    }
}

#[derive(Clone, Copy)]
pub struct DefenseBuild {
    pub def: DefId,
    pub site: Site,
    pub footprint: Rect,
}

pub struct DefensePlan {
    pub area: Point,
    pub template: &'static str,
    pub layouts: usize,
    pub budget: f32,
    pub cost: f32,
    pub orders: Vec<DefenseBuild>,
}

/// Full telemetry captured during one [`plan_traced`] defense evaluation.
#[derive(Default)]
pub struct DefenseTrace {
    /// Cached site snapshots for the 1 Hz map overlay.
    pub site_snapshots: Vec<SiteSnapshot>,
    /// Perceptron evaluations (`defense.worth`, `defense.spend`, `defense.template`).
    pub perceptrons: Vec<PerceptronEval>,
    /// Detailed template/budget/placement vetoes.
    pub vetoes: Vec<String>,
    /// Optional minimal input fixture for generating a regression test.
    pub test_fixture: Option<Value>,
}

pub struct PlanningArea<'a> {
    pub navigation: Navigation<'a>,
    pub home: Point,
    pub surface_target: DefId,
    pub air_target: Option<DefId>,
    pub economy: Economy,
    pub hostiles: &'a [Point],
    pub team: &'a [Unit],
    pub visible: &'a [Unit],
    pub terrain: Option<&'a Terrain>,
    pub kind: FactoryKind,
    pub clusters: &'a [Cluster],
    pub passages: &'a [Chokepoint],
    pub strongpoints: &'a [Strongpoint],
    pub deposits: &'a [Deposit],
    pub reserved: &'a [Rect],
    pub blocked: &'a [(DefId, Point, i32)],
}

type Catalog = Vec<(Role, DefId, Resources)>;

/// Resolve faction and terrain roles against this builder's legal menu. Omit
/// unsupported roles so the template search can try another layout.
fn catalog(ai: &Native, builder: Unit, prefix: &str, water: bool) -> Catalog {
    use Role::{AntiAir, Artillery, Barrier, Heavy, Light, Radar};
    let build_options = ai.build_options(builder.def);
    let roles: &[(Role, &[&str])] = match (water, prefix) {
        (true, "leg") => &[
            (Light, &["ctl"]),
            (Heavy, &["fmg"]),
            (AntiAir, &["frl"]),
            (Barrier, &["fdrag"]),
            (Radar, &["frad"]),
        ],
        // The floating rocket tower (frt) is air-only. A sea defense
        // template needs a submerged threat response in its first slot.
        (true, _) => &[
            (Light, &["tl"]),
            (Heavy, &["fhlt"]),
            (AntiAir, &["frt"]),
            (Barrier, &["fdrag"]),
            (Radar, &["frad"]),
        ],
        (false, "leg") => &[
            (Light, &["lht"]),
            (Heavy, &["mg", "bastion"]),
            (Artillery, &["cluster"]),
            (AntiAir, &["rl", "flak"]),
            (Barrier, &["drag"]),
            (Radar, &["rad"]),
        ],
        (false, _) => &[
            (Light, &["llt"]),
            (Heavy, &["hlt"]),
            (
                Artillery,
                if prefix == "arm" {
                    &["guard"]
                } else {
                    &["pun"]
                },
            ),
            (AntiAir, &["rl"]),
            (Barrier, &["drag"]),
            (Radar, &["rad"]),
        ],
    };
    roles
        .iter()
        .filter_map(|&(role, options)| {
            let def = options
                .iter()
                .filter_map(|suffix| ai.def(&format!("{prefix}{suffix}")))
                .find(|def| build_options.contains(def))?;
            Some((role, def, Resources::cost(ai, def)))
        })
        .collect()
}

fn role_def(catalog: &Catalog, role: Role) -> Option<(DefId, Resources)> {
    catalog
        .iter()
        .find(|&&(kind, _, _)| kind == role)
        .map(|&(_, def, cost)| (def, cost))
}

struct SiteFacts {
    center: Point,
    toward: Point,
    width: f32,
    choke: f32,
    air: f32,
    features: DefenseFeatures,
}

/// Consider the local base and fields with an operating extractor. A field earns
/// full credit for active income and partial credit for future expansion.
fn candidates(
    area: &PlanningArea<'_>,
    builder: Unit,
    extractors: &[Point],
    radius: f32,
) -> Vec<(Point, f32, f32)> {
    let mut sites = Vec::new();
    let mut home_covered = false;
    for cluster in area
        .clusters
        .iter()
        .filter(|cluster| cluster.center.distance(builder.point) < PLAN_RANGE)
    {
        let claimed = cluster
            .deposits
            .iter()
            .map(|&i| area.deposits[i])
            .filter(|spot| {
                extractors
                    .iter()
                    .any(|&mex| mex.distance(spot.point) <= radius)
            })
            .map(|spot| spot.income)
            .sum::<f32>();
        if claimed <= 0.0 {
            continue;
        }
        let home = cluster.center.distance(area.home) <= 250.0;
        home_covered |= home;
        let value = ((claimed + 0.25 * (cluster.income - claimed)) / 9.0
            + if home { 0.46 } else { 0.0 })
        .min(1.0);
        sites.push((cluster.center, cluster.width, value));
    }
    if !home_covered && area.home.distance(builder.point) < PLAN_RANGE {
        sites.push((area.home, 120.0, 0.48));
    }
    // Field sites stay anchored on their fields. A hilltop or passage is a
    // separate candidate, offered only while it screens one of them.
    if area.kind != FactoryKind::Water {
        let held: Vec<_> = sites
            .iter()
            .map(|&(point, _, value)| (point, value))
            .collect();
        for &strongpoint in area.strongpoints {
            let point = strongpoint.point;
            if point.distance(builder.point) >= PLAN_RANGE {
                continue;
            }
            let value = high_ground::guard_value(strongpoint, held.iter().copied(), area.hostiles);
            if let Some(value) = value {
                sites.push((point, STRONGPOINT_SPAN, value));
            }
        }
    }
    sites
}

/// Pick a nearby passage only within 60 degrees of the predicted approach.
/// An enemy already closer than the passage takes precedence. The site
/// stays anchored at the field, so a pass cannot draw the builder away.
fn approach_passage(passages: &[Chokepoint], center: Point, enemy: Point) -> Option<&Chokepoint> {
    let enemy_distance = center.distance(enemy);
    passages
        .iter()
        .filter(|passage| {
            let p = passage.center;
            let distance = center.distance(p);
            let dot =
                (enemy.x - center.x) * (p.x - center.x) + (enemy.z - center.z) * (p.z - center.z);
            (96.0..=480.0).contains(&distance)
                && distance < enemy_distance
                && dot > 0.5 * distance * enemy_distance
                && passage.score > 0.0
        })
        .max_by(|a, b| a.score.total_cmp(&b.score))
}

/// Fraction of nine parallel lanes that stay open at three depths.
/// This also works on maps where the passage survey finds no bottlenecks.
fn frontage(terrain: Option<&Terrain>, center: Point, toward: Point, water: bool) -> f32 {
    let Some(terrain) = terrain else { return 1.0 };
    let span = center.distance(toward).max(1.0);
    let dx = (toward.x - center.x) / span;
    let dz = (toward.z - center.z) / span;
    let open = (-4..=4)
        .filter(|&lane| {
            let across = lane as f32 * 44.0;
            [88.0, 152.0, 216.0].into_iter().all(|ahead| {
                let point = Point {
                    x: center.x + ahead * dx - across * dz,
                    z: center.z + ahead * dz + across * dx,
                };
                terrain.index(point).is_some_and(|i| {
                    if water {
                        terrain.water_at_least(i, 16.0)
                    } else {
                        terrain.passable(
                            i,
                            Movement {
                                max_slope: 0.22,
                                max_depth: 14.0,
                            },
                        )
                    }
                })
            })
        })
        .count();
    open as f32 / 9.0
}

/// Cap each category before mixing them. A cluster with ample surface
/// defenses can still be exposed to aircraft. The cost of a dual-purpose
/// tower contributes to each category only within its corresponding range.
struct Coverage {
    point: Point,
    metal: f32,
    surface_range: f32,
    air_range: f32,
}

fn local_coverage(defenses: &[Coverage], center: Point, width: f32, need: f32, air: f32) -> f32 {
    let (mut ground, mut flying) = (0.0, 0.0);
    for defense in defenses {
        let distance = center.distance(defense.point);
        let covers = |range: f32| range > 0.0 && distance < range.min(600.0) + width * 0.32;
        if covers(defense.surface_range) {
            ground += defense.metal;
        }
        if covers(defense.air_range) {
            flying += defense.metal;
        }
    }
    (1.0 - air) * (ground / need).min(1.0) + air * (flying / need).min(1.0)
}

/// Select the best affordable plan that this particular builder can reach.
/// The caller shares its movement cache with the expansion planner.
#[allow(dead_code)]
pub fn plan(
    ai: &Native,
    model: &DefenseModels,
    prefix: &str,
    builder: Unit,
    area: PlanningArea<'_>,
) -> Option<DefensePlan> {
    plan_traced(ai, model, prefix, builder, area, false).0
}

/// Evaluate defense sites and templates while optionally capturing perceptron
/// traces and placement vetoes for telemetry.
pub fn plan_traced(
    ai: &Native,
    model: &DefenseModels,
    prefix: &str,
    builder: Unit,
    area: PlanningArea<'_>,
    capture_trace: bool,
) -> (Option<DefensePlan>, DefenseTrace) {
    let mut trace = DefenseTrace::default();
    let water = area.kind == FactoryKind::Water;
    let catalog = catalog(ai, builder, prefix, water);
    if catalog.is_empty() {
        if capture_trace {
            trace
                .vetoes
                .push("no legal defense roles in builder menu".into());
        }
        return (None, trace);
    }
    let budget = Resources {
        metal: (area.economy.metal - 70.0).max(0.0) + area.economy.metal_income * 8.0,
        energy: (area.economy.energy - 240.0).max(0.0) + area.economy.energy_income * 12.0,
    };
    let economy =
        (0.6 * budget.metal / 900.0 + 0.4 * area.economy.metal_income / 24.0).clamp(0.0, 1.0);
    let extractors: Vec<_> = area
        .team
        .iter()
        .filter(|u| u.ready && ai.is_extractor(u.def))
        .map(|u| u.point)
        .collect();
    let weapons: Vec<_> = area
        .team
        .iter()
        .filter(|u| ai.speed(u.def) <= 0.0)
        .filter_map(|u| {
            let range = |target| ai.combat_profile_against(u.def, target).range;
            let surface_range = range(area.surface_target);
            let air_range = area.air_target.map_or(0.0, range);
            (surface_range > 0.0 || air_range > 0.0).then(|| Coverage {
                point: u.point,
                metal: ai.cost(u.def, ai.metal),
                surface_range,
                air_range,
            })
        })
        .collect();
    let threats: Vec<_> = area
        .visible
        .iter()
        .filter_map(|u| {
            let profile = ai.combat_profile(u.def);
            (u.ready && profile.dps > 0.0).then(|| (u.point, ai.flies(u.def), profile.dps))
        })
        .collect();
    let distance = ai.build_distance(builder.def);
    let reach = |point| area.navigation.approach(point, distance).is_some();
    let mut worth_candidates = Vec::new();
    let mut sites: Vec<_> = candidates(
        &area,
        builder,
        &extractors,
        ai.extractor_radius().clamp(32.0, 64.0),
    )
    .into_iter()
    .filter_map(|(center, span, value)| {
        let toward = area
            .hostiles
            .iter()
            .copied()
            .min_by(|a, b| a.distance(center).total_cmp(&b.distance(center)))?;
        let exposure = (1.0 - center.distance(toward) / 3_600.0).clamp(0.0, 1.0);
        let mut threat_dps = 0.0;
        let mut air_dps = 0.0;
        for &(point, flying, dps) in &threats {
            let local = (1.0 - center.distance(point) / 1_450.0).max(0.0) * dps;
            threat_dps += local;
            if flying {
                air_dps += local;
            }
        }
        let pressure = (threat_dps / 150.0).clamp(0.0, 1.0);
        let passage = if water {
            None
        } else {
            approach_passage(area.passages, center, toward)
        };
        let toward = passage.map_or(toward, |p| p.center);
        let lanes = frontage(area.terrain, center, toward, water);
        // Nine sample lanes spaced 44 units apart span 352 world units.
        let open = passage.map_or(lanes, |p| lanes.min(p.width / 352.0));
        let width = (span + 90.0).max(130.0 + 160.0 * open);
        // Keep an air response available at home between passes. Direct
        // observations determine the mix during an active engagement.
        let air =
            if threat_dps == 0.0 && area.air_target.is_some() && center.distance(area.home) < 480.0
            {
                0.55
            } else {
                (air_dps / threat_dps.max(20.0)).clamp(0.0, 1.0)
            };
        let need = 110.0 + width * 0.50 + 230.0 * exposure + 200.0 * pressure;
        let coverage = local_coverage(&weapons, center, width, need, air);
        let features = DefenseFeatures {
            value,
            exposure,
            pressure,
            coverage,
            economy,
            span: (width / 600.0).min(1.0),
        };
        let priority = if capture_trace {
            let (priority, worth_trace) = model.trace_worth(features);
            let eligible = priority.is_some();
            trace.site_snapshots.push(SiteSnapshot {
                x: center.x,
                z: center.z,
                value: features.value,
                exposure: features.exposure,
                pressure: features.pressure,
                coverage: features.coverage,
                economy: features.economy,
                span: features.span,
                worth: worth_trace.score,
                threshold: model.worth_threshold(),
                eligible,
            });
            worth_candidates.push(PerceptronCandidate {
                label: format!("site ({:.0}, {:.0})", center.x, center.z),
                threshold: Some(model.worth_threshold()),
                accepted: eligible,
                note: (!eligible).then(|| {
                    format!(
                        "worth {:.3} < threshold {:.3}",
                        worth_trace.score,
                        model.worth_threshold()
                    )
                }),
                trace: worth_trace,
            });
            priority?
        } else {
            model.priority(features)?
        };
        Some((
            priority,
            SiteFacts {
                center,
                toward,
                width,
                choke: 1.0 - open,
                air,
                features,
            },
        ))
    })
    .collect();
    if capture_trace {
        if worth_candidates.is_empty() {
            trace
                .vetoes
                .push("no candidate sites within PLAN_RANGE".into());
        }
        trace.perceptrons.push(PerceptronEval {
            model: "defense.worth",
            feature_names: DEFENSE_FEATURE_NAMES.to_vec(),
            candidates: worth_candidates,
        });
    }
    sites.sort_by(|a, b| b.0.total_cmp(&a.0));
    let slots = Placement {
        ai,
        area: &area,
        catalog: &catalog,
        reach: &reach,
    };
    let mut spend_candidates = Vec::new();
    for (_, site) in sites.into_iter().take(3) {
        if capture_trace {
            let site_features = site.features;
            let (plan, spend_cand, tmpl_eval, site_vetoes) =
                slots.best_plan_traced(model, budget, site);
            spend_candidates.push(spend_cand);
            if let Some(eval) = tmpl_eval {
                trace.perceptrons.push(eval);
            }
            trace.vetoes.extend(site_vetoes);
            if let Some(plan) = plan {
                trace.perceptrons.push(PerceptronEval {
                    model: "defense.spend",
                    feature_names: DEFENSE_FEATURE_NAMES.to_vec(),
                    candidates: spend_candidates,
                });
                trace.test_fixture = Some(json!({
                    "kind": "defense",
                    "site_features": site_features,
                    "budget_metal": budget.equivalent(),
                    "template": plan.template,
                }));
                return (Some(plan), trace);
            }
        } else if let Some(plan) = slots.best_plan(model, budget, site) {
            return (Some(plan), trace);
        }
    }
    if capture_trace && !spend_candidates.is_empty() {
        trace.perceptrons.push(PerceptronEval {
            model: "defense.spend",
            feature_names: DEFENSE_FEATURE_NAMES.to_vec(),
            candidates: spend_candidates,
        });
    }
    (None, trace)
}

struct Placement<'a> {
    ai: &'a Native,
    area: &'a PlanningArea<'a>,
    catalog: &'a Catalog,
    reach: &'a dyn Fn(Point) -> bool,
}

struct LayoutFit {
    remaining: Resources,
    headroom: f32,
    footprints: Vec<Rect>,
    orders: Vec<DefenseBuild>,
}

impl Placement<'_> {
    /// Rank only layouts whose required central copy fits the budget. Try the
    /// next score if the terrain or existing reservations prevent placement.
    fn best_plan(
        &self,
        model: &DefenseModels,
        budget: Resources,
        site: SiteFacts,
    ) -> Option<DefensePlan> {
        let cap = model.spend(site.features, budget.equivalent());
        let mut rankings: Vec<_> = TEMPLATES
            .iter()
            .filter_map(|template| {
                let slots = template.slots(site.center, site.toward, 0.0);
                let mut cost = Resources {
                    metal: 0.0,
                    energy: 0.0,
                };
                for slot in slots.iter().filter(|slot| slot.required) {
                    let slot_cost = role_def(self.catalog, slot.role)?.1;
                    cost.metal += slot_cost.metal;
                    cost.energy += slot_cost.energy;
                }
                (budget.remaining(cost).available() && cost.equivalent() <= cap).then(|| {
                    let score =
                        model.rank(template_features(template, &site, cost.equivalent(), cap));
                    (score, template)
                })
            })
            .collect();
        rankings.sort_by(|a, b| b.0.total_cmp(&a.0));
        rankings
            .into_iter()
            .find_map(|(_, template)| self.fit(template, &site, cap, budget))
    }

    fn best_plan_traced(
        &self,
        model: &DefenseModels,
        budget: Resources,
        site: SiteFacts,
    ) -> (
        Option<DefensePlan>,
        PerceptronCandidate,
        Option<PerceptronEval>,
        Vec<String>,
    ) {
        let (cap, spend_trace) = model.trace_spend(site.features, budget.equivalent());
        let spend_cand = PerceptronCandidate {
            label: format!(
                "site ({:.0}, {:.0}) cap={cap:.0}M",
                site.center.x, site.center.z
            ),
            threshold: None,
            accepted: cap > 0.0,
            note: Some(format!(
                "budget_cap={:.0}M raw_metal_eq={:.0}M",
                cap,
                budget.equivalent()
            )),
            trace: spend_trace,
        };
        let mut vetoes = Vec::new();
        let mut ranked = Vec::new();
        let mut unranked_candidates = Vec::new();
        for template in TEMPLATES {
            let slots = template.slots(site.center, site.toward, 0.0);
            let mut cost = Resources {
                metal: 0.0,
                energy: 0.0,
            };
            let mut missing_role = None;
            for slot in slots.iter().filter(|slot| slot.required) {
                match role_def(self.catalog, slot.role) {
                    Some((_, slot_cost)) => {
                        cost.metal += slot_cost.metal;
                        cost.energy += slot_cost.energy;
                    }
                    None => {
                        missing_role = Some(slot.role);
                        break;
                    }
                }
            }
            if let Some(role) = missing_role {
                let reason = format!("missing role {role:?}");
                vetoes.push(format!("{}: {reason}", template.id));
                let features = template_features(template, &site, cost.equivalent(), cap);
                let (_, tmpl_trace) = model.trace_template(features);
                unranked_candidates.push(PerceptronCandidate {
                    label: template.id.into(),
                    threshold: None,
                    accepted: false,
                    note: Some(reason),
                    trace: tmpl_trace,
                });
                continue;
            }
            if !budget.remaining(cost).available() || cost.equivalent() > cap {
                let reason = if !budget.remaining(cost).available() {
                    format!(
                        "over resource budget ({:.0}M/{:.0}E > {:.0}M/{:.0}E)",
                        cost.metal, cost.energy, budget.metal, budget.energy
                    )
                } else {
                    format!("over spend cap ({:.0}M > {:.0}M)", cost.equivalent(), cap)
                };
                vetoes.push(format!("{}: {reason}", template.id));
                let features = template_features(template, &site, cost.equivalent(), cap);
                let (_, tmpl_trace) = model.trace_template(features);
                unranked_candidates.push(PerceptronCandidate {
                    label: template.id.into(),
                    threshold: None,
                    accepted: false,
                    note: Some(reason),
                    trace: tmpl_trace,
                });
                continue;
            }
            let (score, tmpl_trace) =
                model.trace_template(template_features(template, &site, cost.equivalent(), cap));
            ranked.push((score, template, tmpl_trace));
        }
        ranked.sort_by(|a, b| b.0.total_cmp(&a.0));
        let mut chosen: Option<DefensePlan> = None;
        let mut tmpl_candidates = Vec::with_capacity(ranked.len() + unranked_candidates.len());
        for (_, template, tmpl_trace) in ranked {
            if chosen.is_some() {
                tmpl_candidates.push(PerceptronCandidate {
                    label: template.id.into(),
                    threshold: None,
                    accepted: false,
                    note: Some("not needed (higher template placed)".into()),
                    trace: tmpl_trace,
                });
                continue;
            }
            if let Some(plan) = self.fit(template, &site, cap, budget) {
                tmpl_candidates.push(PerceptronCandidate {
                    label: template.id.into(),
                    threshold: None,
                    accepted: true,
                    note: Some(format!(
                        "placed {} copy/copies ({} slots, {:.0}M)",
                        plan.layouts,
                        plan.orders.len(),
                        plan.cost
                    )),
                    trace: tmpl_trace,
                });
                chosen = Some(plan);
            } else {
                let reason = "placement failed (overlap, blocked, or unreachable)".to_owned();
                vetoes.push(format!("{}: {reason}", template.id));
                tmpl_candidates.push(PerceptronCandidate {
                    label: template.id.into(),
                    threshold: None,
                    accepted: false,
                    note: Some(reason),
                    trace: tmpl_trace,
                });
            }
        }
        tmpl_candidates.extend(unranked_candidates);
        let tmpl_eval = (!tmpl_candidates.is_empty()).then_some(PerceptronEval {
            model: "defense.template",
            feature_names: TEMPLATE_FEATURE_NAMES.to_vec(),
            candidates: tmpl_candidates,
        });
        (chosen, spend_cand, tmpl_eval, vetoes)
    }

    /// Attempt the center first. Snapshot the partial budget and vector lengths
    /// before each additional copy so a failed side can be rolled back as a unit.
    fn fit(
        &self,
        template: &Template,
        site: &SiteFacts,
        cap: f32,
        budget: Resources,
    ) -> Option<DefensePlan> {
        let requested = template.slots(site.center, site.toward, site.width);
        let mut fit = LayoutFit {
            remaining: budget,
            headroom: cap,
            footprints: self.area.reserved.to_vec(),
            orders: Vec::new(),
        };
        let mut layouts = 0;
        for copy in requested.chunk_by(|a, b| a.copy == b.copy) {
            let saved = (
                fit.orders.len(),
                fit.footprints.len(),
                fit.remaining,
                fit.headroom,
            );
            let fits = copy
                .iter()
                .filter(|slot| slot.required)
                .all(|slot| self.add(slot.role, slot.point, site.toward, &mut fit));
            if !fits {
                if layouts == 0 {
                    return None;
                }
                fit.orders.truncate(saved.0);
                fit.footprints.truncate(saved.1);
                fit.remaining = saved.2;
                fit.headroom = saved.3;
                continue;
            }
            layouts += 1;
        }
        for copy in requested.chunk_by(|a, b| a.copy == b.copy).take(1) {
            for slot in copy.iter().filter(|slot| !slot.required) {
                self.add(slot.role, slot.point, site.toward, &mut fit);
            }
        }
        (!fit.orders.is_empty()).then_some(DefensePlan {
            area: site.center,
            template: template.id,
            layouts,
            budget: cap,
            cost: cap - fit.headroom,
            orders: fit.orders,
        })
    }

    /// How a tower in this role fires, if terrain should steer where it goes.
    fn firing(&self, role: Role, def: DefId) -> Option<Firing> {
        let surface = matches!(role, Role::Light | Role::Heavy | Role::Artillery);
        (surface && self.area.kind != FactoryKind::Water)
            .then(|| {
                self.ai
                    .combat_profile_against(def, self.area.surface_target)
            })
            .and_then(high_ground::firing)
    }

    /// Build one slot on the best nearby ground that fits. `toward` is where
    /// the enemy is expected from.
    fn add(&self, role: Role, origin: Point, toward: Point, fit: &mut LayoutFit) -> bool {
        let Some((def, cost)) = role_def(self.catalog, role) else {
            return false;
        };
        // Neighboring copies share radar. A cheap sensor can cover several
        // nearby sites, so skip its cost and leave room for other buildings.
        if role == Role::Radar
            && (self
                .area
                .team
                .iter()
                .any(|unit| unit.def == def && unit.point.distance(origin) < 850.0)
                || fit
                    .orders
                    .iter()
                    .any(|order| order.def == def && order.site.point.distance(origin) < 850.0))
        {
            return true;
        }
        let balance = fit.remaining.remaining(cost);
        if !balance.available() || cost.equivalent() > fit.headroom {
            return false;
        }
        let fits = |site: Site| {
            let footprint = self.ai.footprint(def, site);
            (self.reach)(site.point)
                && !fit
                    .footprints
                    .iter()
                    .any(|&other| footprint.overlaps(other))
                && !self
                    .area
                    .blocked
                    .iter()
                    .any(|&(kind, point, _)| kind == def && site.point.distance(point) <= 32.0)
                && !self
                    .area
                    .deposits
                    .iter()
                    .any(|spot| footprint.overlaps(Rect::around(spot.point, 36.0, 36.0)))
        };
        let map = self.ai.map_size();
        let siting = Siting {
            origin,
            threat: toward,
            firing: self.firing(role, def),
        };
        let mut options: Vec<_> = high_ground::offsets(origin)
            .filter(|point| point.on_map(map))
            .map(|point| {
                let score = high_ground::site_score(self.area.terrain, siting, point);
                (score.total, point)
            })
            .collect();
        options.sort_by(|a, b| b.0.total_cmp(&a.0));
        // Ask the engine about the best spots first and stop at one that fits.
        let site = options
            .into_iter()
            .take(SITE_ATTEMPTS)
            .filter_map(|(_, point)| {
                self.ai
                    .site(def, point, 44.0, 0)
                    .filter(|site| site.point.distance(point) <= high_ground::SNAP_TOLERANCE)
            })
            .find(|&site| site.point.distance(origin) <= high_ground::SITING_RADIUS && fits(site));
        let Some(site) = site else { return false };
        fit.remaining = balance;
        fit.headroom -= cost.equivalent();
        let footprint = self.ai.footprint(def, site);
        fit.footprints.push(footprint);
        fit.orders.push(DefenseBuild {
            def,
            site,
            footprint,
        });
        true
    }
}

/// Measure how closely a template fits this site. Each input describes a match on
/// a zero-to-one scale, allowing the same weights to rank all layouts.
fn template_features(
    template: &Template,
    site: &SiteFacts,
    cost: f32,
    cap: f32,
) -> TemplateFeatures {
    let style = template.traits;
    let need = site.features;
    let match_value = |actual: f32, desired: f32| 1.0 - (actual - desired).abs();
    let ground =
        (0.50 + 0.23 * need.exposure + 0.30 * need.pressure - 0.40 * site.air).clamp(0.0, 1.0);
    TemplateFeatures {
        ground: match_value(style.ground, ground),
        air: match_value(style.air, site.air),
        terrain: (match_value(style.choke, site.choke)
            + match_value(style.range, 1.0 - site.choke))
            * 0.5,
        economy: match_value(
            style.strength,
            (0.16 + 0.54 * need.economy + 0.30 * need.pressure).clamp(0.0, 1.0),
        ),
        coverage: match_value(style.flank, need.span.max(0.24) * (1.0 - 0.7 * site.choke)),
        cost: 1.0 - cost / cap.max(1.0),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn defenses_face_a_relevant_passage_unless_the_enemy_has_already_crossed_it() {
        let center = Point { x: 500.0, z: 500.0 };
        let pass = |x, z, score| Chokepoint {
            center: Point { x, z },
            width: 140.0,
            score,
            approaches: Default::default(),
            anchors: [center; 2],
            detour: None,
        };
        let passages = [
            pass(250.0, 500.0, 1.0),  // behind
            pass(600.0, 850.0, 0.9),  // off the approach
            pass(1100.0, 500.0, 0.8), // too far
            pass(810.0, 580.0, 0.7),
            pass(750.0, 490.0, 0.1),
        ];
        let choose = |x| approach_passage(&passages, center, Point { x, z: 500.0 });
        assert_eq!(choose(2000.0).unwrap().center, passages[3].center);
        assert!(choose(660.0).is_none());
    }

    #[test]
    fn weights_favor_a_ground_post_on_the_ground_and_an_air_post_under_air_attack() {
        let model = DefenseModels::default_model();
        let template = |id| TEMPLATES.iter().find(|t| t.id == id).unwrap();
        let origin = Point {
            x: 1000.0,
            z: 1000.0,
        };
        let score = |id, air| {
            let site = SiteFacts {
                center: origin,
                toward: origin,
                width: 200.0,
                choke: 0.4,
                air,
                features: DefenseFeatures {
                    economy: 0.2,
                    pressure: 0.3,
                    span: 0.33,
                    ..DefenseFeatures::default()
                },
            };
            model.rank(template_features(template(id), &site, 100.0, 240.0))
        };
        assert!(score("watchpost", 0.0) > score("anti_air_post", 0.0));
        assert!(score("watchpost", 0.9) < score("anti_air_post", 0.9));
    }

    #[test]
    fn coverage_respects_the_appropriate_range_and_cannot_substitute_ground_for_air() {
        let center = Point {
            x: 1000.0,
            z: 1000.0,
        };
        let tower = Coverage {
            point: Point {
                x: 1200.0,
                z: 1000.0,
            },
            metal: 900.0,
            surface_range: 380.0,
            air_range: 90.0,
        };
        let cover = |air| local_coverage(std::slice::from_ref(&tower), center, 100.0, 200.0, air);
        assert_eq!(cover(0.0), 1.0);
        assert_eq!(cover(0.5), 0.5);
        assert_eq!(cover(1.0), 0.0);
        let aa = Coverage {
            surface_range: 0.0,
            air_range: 400.0,
            ..tower
        };
        assert_eq!(local_coverage(&[aa], center, 100.0, 200.0, 0.0), 0.0);
    }
}
