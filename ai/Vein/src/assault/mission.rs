//! Choose what a squad should do before tactical movement and firing.

use super::engagement::DECLINE_RADIUS;
use super::{Battle, Mission, Squad, TargetSearch, TargetSource};
use crate::assault_target::{
    AssaultTarget, EconomyAsset, continue_search, find_juicy_target, search_prospects,
};
use crate::hysteresis::{Change, Held, Hold};
use crate::mission_model::{FEATURES, MissionModel};
use crate::native::{DefId, UnitId};
use crate::navigation::Navigation;
use crate::squad::posture::Posture;
use crate::strategy::Point;
use crate::threat::Layer;
use crate::trace::{DecisionRecord, PerceptronCandidate, PerceptronEval, Tracer};
use std::collections::{BTreeMap, BTreeSet};

/// Rough distance over which two assignments cover the same fight.
const SHARED_AREA: f32 = 650.0;
/// A squad keeps its objective for 20 seconds, and after that until another
/// scores clearly higher.
const MISSION_HOLD: Hold = Hold {
    min_frames: 600,
    margin: 0.10,
};
/// Risk at which an approach looks hopeless: enemy damage one and a half
/// times our own and our support's.
const OVERWHELMING_RISK: f32 = 0.6;
/// An enemy this far beyond its weapon range of an asset is about to hit it.
const ATTACK_MARGIN: f32 = 100.0;

pub(super) struct ProtectedAsset {
    /// The friendly unit, or `None` for a piece of ground.
    pub unit: Option<UnitId>,
    pub point: Point,
    pub value: f32,
}

pub(super) struct Commitment {
    pub target: AssaultTarget,
    pub power: f32,
}

/// What every candidate of one squad is judged against.
struct Assessor<'a> {
    def: DefId,
    layer: Layer,
    origin: Point,
    speed: f32,
    power: f32,
    previous: Option<Mission>,
    commitments: &'a BTreeMap<u32, Commitment>,
    model: &'a MissionModel,
}

struct Candidate {
    target: AssaultTarget,
    inputs: [f32; FEATURES.len()],
    score: f64,
    /// This screens one of our units, and an enemy can hit it now.
    urgent: bool,
}

/// Whether two candidates are the same objective, so that a moving builder or
/// a drifting rally point does not read as a change of mind.
fn same_target(previous: AssaultTarget, next: AssaultTarget) -> bool {
    if previous.source != next.source {
        return false;
    }
    if next.source == TargetSource::Regroup {
        return true;
    }
    match next.probe {
        Some(probe) => previous.probe == Some(probe),
        None => {
            previous.point.distance(next.point) <= 96.0
                || (next.unit.is_some() && previous.unit == next.unit)
        }
    }
}

fn position(source: TargetSource, point: Point, value: f32) -> AssaultTarget {
    AssaultTarget {
        source,
        point,
        value,
        probe: None,
        unit: None,
    }
}

/// What cannot wait out the hold: one of our units coming under attack, or,
/// before contact only, the held objective looking hopeless while the best
/// alternative does not.
fn emergency(best: &Candidate, current: &Candidate, engaged: bool) -> bool {
    let risk = |candidate: &Candidate| candidate.inputs[1];
    (best.urgent && !current.urgent)
        || (!engaged && risk(current) >= OVERWHELMING_RISK && risk(best) < OVERWHELMING_RISK)
}

/// Decide whether the best candidate (first in the list) replaces the held
/// mission. A squad already fighting is only pulled away by an emergency or by
/// its objective disappearing.
fn settle(
    slot: &mut Option<Held<Mission>>,
    candidates: &[Candidate],
    engaged: bool,
    origin: Point,
    frame: i32,
) -> Change {
    let Some(best) = candidates.first() else {
        *slot = None;
        return Change::Lost;
    };
    let fresh = Mission {
        target: best.target,
        approach_from: origin,
    };
    let Some(held) = slot else {
        *slot = Some(Held::new(fresh, frame));
        return Change::First;
    };
    let mission = held.get();
    let current = candidates
        .iter()
        .find(|candidate| same_target(mission.target, candidate.target));
    let gain = current.map(|current| best.score - current.score);
    let urgent = current.is_some_and(|current| emergency(best, current, engaged));
    let rule = if engaged { Hold::LOCKED } else { MISSION_HOLD };
    let change = held.offer(rule, frame, fresh, gain, urgent);
    if let (Change::Keep, Some(current)) = (change, current) {
        // Same objective, so keep the approach but follow where it moved.
        held.refresh(Mission {
            target: current.target,
            ..mission
        });
    }
    change
}

/// Discount distant and aging contacts. The same estimate informs both the
/// importance of screening an asset and the risk of fighting around it.
impl Battle<'_> {
    /// Whether a visible enemy has this point within weapon range, or nearly.
    fn under_attack(&self, point: Point) -> bool {
        self.visible.iter().any(|contact| {
            contact.profile.dps > 0.0
                && contact.unit.point.distance(point) <= contact.profile.range + ATTACK_MARGIN
        })
    }

    fn mission_threat(&self, def: DefId, point: Point) -> f32 {
        self.threats
            .values()
            .filter_map(|threat| {
                let enemy = threat.contact.unit;
                let distance = point.distance(enemy.point);
                if distance > threat.contact.profile.range + 900.0 {
                    return None;
                }
                let weapon = self.ai.combat_profile_against(enemy.def, def);
                let outside_range = (distance - weapon.range).max(0.0);
                let proximity = (1.0 - outside_range / 900.0).max(0.0);
                let age = (self.frame - threat.seen).max(0) as f32;
                Some(weapon.dps * proximity * (120.0 / (120.0 + age)))
            })
            .sum()
    }

    /// Build reachable alternatives, score each on the same scale, and let
    /// [`settle`] decide whether the squad changes its mind.
    /// Return whether a raid or scout probe was available in this pass.
    #[allow(clippy::too_many_arguments)]
    pub(super) fn choose_mission(
        &self,
        squad: &mut Squad,
        search: TargetSearch<'_>,
        assets: &[EconomyAsset],
        sectors: &[Point],
        navigation: &Navigation<'_>,
        range: f32,
        power: f32,
        home: Point,
        protected: &[ProtectedAsset],
        commitments: &BTreeMap<u32, Commitment>,
        model: &MissionModel,
        tracer: &mut Tracer,
    ) -> bool {
        let def = squad.def;
        let speed = self.ai.speed(def).max(1.0);
        let previous = squad.mission();
        let layer = Layer::of(self.ai, def);
        let reachable = |point| navigation.approach(point, range * 0.75).is_some();
        let attackable = |asset: &EconomyAsset| {
            self.economy.get(&asset.unit).is_some_and(|entry| {
                let weapon = self.ai.combat_profile_against(def, entry.def);
                weapon.dps > 0.0
                    && navigation
                        .approach(asset.point, weapon.range * 0.75)
                        .is_some()
            })
        };
        let mut targets = Vec::with_capacity(protected.len() + 5);
        if let Some(primary) = find_juicy_target(assets, search.origin, attackable) {
            targets.push(primary);
            // Offer a different raid area when the primary is crowded.
            targets.extend(find_juicy_target(assets, search.origin, |asset| {
                asset.point.distance(primary.point) > SHARED_AREA && attackable(asset)
            }));
        }
        if let Some(scout) = search_prospects(&search, |point, _| reachable(point))
            .or_else(|| continue_search(search, sectors, squad.id, reachable))
        {
            targets.push(scout);
            let other_area =
                |point: Point| point.distance(scout.point) > SHARED_AREA && reachable(point);
            targets.extend(
                search_prospects(&search, |point, _| other_area(point))
                    .or_else(|| continue_search(search, sectors, squad.id, other_area)),
            );
        }
        let search_available = !targets.is_empty();
        targets.extend(
            protected
                .iter()
                .filter(|asset| reachable(asset.point))
                .map(|asset| AssaultTarget {
                    unit: asset.unit,
                    ..position(TargetSource::Screen, asset.point, asset.value)
                }),
        );
        // Keep a raid or scouting run in the running while it is still
        // possible, even once others of its kind rank above it.
        if let Some(held) = previous.map(|mission| mission.target) {
            let open = match held.probe {
                Some(probe) => !search.scouted.contains(&probe) && reachable(held.point),
                None => {
                    held.source == TargetSource::KnownEconomy
                        && assets
                            .iter()
                            .any(|asset| Some(asset.unit) == held.unit && attackable(asset))
                }
            };
            if open && !targets.iter().any(|&target| same_target(held, target)) {
                targets.push(held);
            }
        }
        let rally = if reachable(home) { home } else { search.origin };
        if reachable(rally) {
            targets.push(position(TargetSource::Regroup, rally, 0.0));
        }

        // Don't offer a raid or probe into the fight the squad just turned
        // down. Screening our own side stays open.
        if let Some(declined) = squad.engagement.declined_point(self.frame) {
            targets.retain(|target| {
                matches!(target.source, TargetSource::Screen | TargetSource::Regroup)
                    || target.point.distance(declined) > DECLINE_RADIUS
            });
        }
        let assessor = Assessor {
            def,
            layer,
            origin: search.origin,
            speed,
            power,
            previous,
            commitments,
            model,
        };
        let mut candidates: Vec<_> = targets
            .into_iter()
            .map(|target| self.assess(&assessor, target))
            .collect();
        candidates.sort_by(|a, b| b.score.total_cmp(&a.score));
        let change = settle(
            &mut squad.mission,
            &candidates,
            squad.engagement.posture() == Posture::Engage,
            search.origin,
            self.frame,
        );
        if change.switched() {
            squad.route = None;
            squad.focus = None;
            if !candidates.is_empty() {
                self.trace_mission(squad, &candidates, change, model, tracer);
            }
        }
        search_available
    }

    /// Fill in one target's model inputs and score.
    fn assess(&self, squad: &Assessor<'_>, target: AssaultTarget) -> Candidate {
        // What is there now, or what is predicted to arrive.
        let threat = self
            .mission_threat(squad.def, target.point)
            .max(self.threat_map.pressure(squad.layer, target.point));
        let pressure = threat / (threat + 100.0);
        let (value, confidence, demand) = match target.source {
            TargetSource::KnownEconomy => {
                let age = target
                    .unit
                    .and_then(|id| self.economy.get(&id))
                    .map_or(0, |entry| (self.frame - entry.seen).max(0))
                    as f32;
                (
                    0.32 + 0.64 * target.value / (target.value + 220.0),
                    0.42 + 0.58 * 300.0 / (300.0 + age),
                    65.0 + threat,
                )
            }
            TargetSource::Screen => (
                0.16 + target.value * (0.20 + 0.88 * pressure),
                1.0,
                45.0 + threat,
            ),
            TargetSource::Regroup => (0.18, 0.85, 0.0),
            source => {
                let confidence = match source {
                    TargetSource::StartBox => 0.70,
                    TargetSource::ExpectedStart => 0.54,
                    _ => 0.47,
                };
                (
                    0.48 + 0.12 * target.value / (target.value + 3.0),
                    confidence,
                    21.0,
                )
            }
        };
        let assigned: f32 = squad
            .commitments
            .values()
            .filter(|assignment| {
                let same_kind = assignment.target.probe.is_some() == target.probe.is_some()
                    && assignment.target.source != TargetSource::Regroup;
                same_kind && assignment.target.point.distance(target.point) < SHARED_AREA
            })
            .map(|assignment| assignment.power)
            .sum();
        let saturation = if demand > 0.0 {
            assigned / (assigned + demand)
        } else {
            0.0
        };
        let travel = squad.origin.distance(target.point) / squad.speed;
        let risk = threat / (threat + squad.power + 0.65 * assigned + 40.0);
        let inputs = [
            value.clamp(0.0, 1.0),
            risk,
            travel / (travel + 60.0),
            confidence,
            saturation,
            f32::from(
                squad
                    .previous
                    .is_some_and(|old| same_target(old.target, target)),
            ),
        ];
        Candidate {
            target,
            score: squad.model.score(inputs),
            inputs,
            urgent: target.source == TargetSource::Screen
                && target.unit.is_some()
                && self.under_attack(target.point),
        }
    }

    fn trace_mission(
        &self,
        squad: &mut Squad,
        candidates: &[Candidate],
        change: Change,
        model: &MissionModel,
        tracer: &mut Tracer,
    ) {
        let target = candidates[0].target;
        let summary = format!(
            "squad {} -> {:?} ({:.0}, {:.0}) score={:.2} reason={}",
            squad.id,
            target.source,
            target.point.x,
            target.point.z,
            candidates[0].score,
            change.label(),
        );
        self.ai.log(&format!("squad mission {summary}"));
        if !tracer.enabled() {
            return;
        }
        let decision_id = tracer.next_decision_id();
        squad.last_decision = Some(decision_id);
        let first_member = squad.members.first().copied();
        let mut shown = BTreeSet::new();
        tracer.decision(
            self.frame,
            DecisionRecord {
                decision_id,
                category: "squad_target",
                actor_id: first_member,
                actor_key: first_member.map(|id| tracer.unit_key(id)),
                pos: Some([target.point.x, target.point.z]),
                outcome: "accepted",
                summary,
                cascade: Vec::new(),
                perceptrons: vec![PerceptronEval {
                    model: "mission",
                    feature_names: FEATURES.to_vec(),
                    candidates: candidates
                        .iter()
                        .enumerate()
                        .filter(|(index, candidate)| {
                            let first_of_source = shown.insert(candidate.target.source);
                            *index < 6 || first_of_source
                        })
                        .map(|(index, candidate)| {
                            let target = candidate.target;
                            PerceptronCandidate {
                                label: format!(
                                    "{:?} ({:.0}, {:.0})",
                                    target.source, target.point.x, target.point.z
                                ),
                                threshold: None,
                                accepted: index == 0,
                                note: None,
                                trace: model.trace(candidate.inputs),
                            }
                        })
                        .collect(),
                }],
                vetoes: Vec::new(),
                test_fixture: None,
            },
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn candidate(x: f32, score: f64, risk: f32, urgent: bool) -> Candidate {
        let mut inputs = [0.0; FEATURES.len()];
        inputs[1] = risk;
        Candidate {
            target: position(TargetSource::Screen, Point { x, z: 0.0 }, 0.3),
            inputs,
            score,
            urgent,
        }
    }

    const ORIGIN: Point = Point { x: 0.0, z: 0.0 };

    #[test]
    fn a_mission_survives_score_changes_but_not_an_emergency() {
        let mut slot = None;
        let held = || candidate(1_000.0, 0.5, 0.1, false);
        settle(&mut slot, &[held()], false, ORIGIN, 0);
        let slightly = [candidate(2_000.0, 0.55, 0.1, false), held()];
        assert_eq!(
            settle(&mut slot, &slightly, false, ORIGIN, 900),
            Change::Keep
        );
        let much = [candidate(2_000.0, 0.8, 0.1, false), held()];
        assert_eq!(settle(&mut slot, &much, false, ORIGIN, 90), Change::Keep);
        assert_eq!(settle(&mut slot, &much, true, ORIGIN, 900), Change::Keep);
        let urgent = [candidate(3_000.0, 0.4, 0.1, true), held()];
        assert_eq!(
            settle(&mut slot, &urgent, true, ORIGIN, 90),
            Change::Emergency
        );
        assert_eq!(slot.unwrap().get().target.point.x, 3_000.0);
        assert_eq!(
            settle(&mut slot, &[held()], true, ORIGIN, 120),
            Change::Lost
        );
    }

    #[test]
    fn a_hopeless_approach_is_abandoned_only_before_contact() {
        let mut slot = None;
        let start = [candidate(1_000.0, 0.5, 0.1, false)];
        settle(&mut slot, &start, false, ORIGIN, 0);
        let options = [
            candidate(2_000.0, 0.4, 0.1, false),
            candidate(1_000.0, 0.2, 0.9, false),
        ];
        assert_eq!(settle(&mut slot, &options, true, ORIGIN, 30), Change::Keep);
        assert_eq!(
            settle(&mut slot, &options, false, ORIGIN, 30),
            Change::Emergency
        );
    }

    #[test]
    fn separate_positional_objectives_do_not_share_a_continuity_bonus() {
        let first = position(TargetSource::Screen, Point { x: 100.0, z: 100.0 }, 0.3);
        let nearby = position(TargetSource::Screen, Point { x: 120.0, z: 130.0 }, 0.3);
        let other = position(TargetSource::Screen, Point { x: 320.0, z: 500.0 }, 0.3);
        assert!(same_target(first, nearby));
        assert!(!same_target(first, other));
        assert!(!same_target(
            first,
            position(TargetSource::Regroup, first.point, 0.0)
        ));
    }
}
