//! Ground worth holding, and where on it a tower should stand.
//!
//! [`hilltops`] surveys the map once. Together with the narrow passages from
//! [`crate::chokepoint`] they form the [`Strongpoint`]s that the defense and
//! army planners may fortify or deny. [`site_score`] then compares spots for
//! one tower, following how Recoil treats height:
//!
//! * Cannons gain about 0.8 units of range per unit they fire downhill. Only
//!   those that lob on a high arc also clear a crest.
//! * Lasers and missiles only lose range to a height difference, and a rise in
//!   between blocks them. They still benefit from a hill because an attacker
//!   shooting uphill loses reach.
//!
//! These are approximations: cell heights are averages, and each weapon's
//! exact height modifier is not read from the engine.

use crate::chokepoint::Chokepoint;
use crate::native::CombatProfile;
use crate::strategy::Point;
use crate::terrain::{Movement, Terrain};
use serde::Serialize;

/// Hilltops must be dry and about this flat to build on, as Recoil's slope
/// measure `1 - normal.y`. 0.04 is about 16 degrees.
const CROWN_SLOPE: f32 = 0.04;
/// A cell's prominence is its height minus the mean height sampled on a ring of
/// this radius (world units).
const RING_RADIUS: f32 = 192.0;
const RING_SAMPLES: usize = 16;
/// Least prominence (height units) that counts as a hilltop.
const MIN_PROMINENCE: f32 = 24.0;
/// Prominence at which a hilltop's quality reaches one.
const FULL_PROMINENCE: f32 = 96.0;
/// Kept hilltops are at least this far apart, and at most this many.
const HILLTOP_SEPARATION: f32 = 320.0;
const MAX_HILLTOPS: usize = 24;

/// A strongpoint screens an asset between these distances from it.
const GUARD_NEAR: f32 = 160.0;
const GUARD_RANGE: f32 = 640.0;
/// Below one, so the asset itself is covered before its outpost.
const GUARD_SHARE: f32 = 0.6;

/// How far a tower may move from its template slot.
pub const SITING_RADIUS: f32 = 96.0;
/// How far the engine may shift a candidate to fit its build grid.
pub const SNAP_TOLERANCE: f32 = 24.0;
const MUZZLE_HEIGHT: f32 = 20.0;
const TARGET_HEIGHT: f32 = 12.0;
/// Recoil's default range change per unit of height for cannons.
const CANNON_HEIGHT_MOD: f32 = 0.8;
/// A typical attacking cannon's range, to value making it shoot uphill.
const ATTACKER_RANGE: f32 = 600.0;
/// Where the enemy is likely to be, as fractions of the tower's range.
const KILL_FRACTIONS: [f32; 4] = [0.4, 0.6, 0.8, 1.0];
const MAX_SAMPLE_RANGE: f32 = 1_300.0;
/// Where a crest must lie to hide a tower.
const CREST_NEAR: f32 = 24.0;
const CREST_FAR: f32 = 160.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fire {
    /// Lasers and missiles: a straight line to the target, no range from height.
    Direct,
    /// Cannons on a low arc: range from height, but a crest blocks them.
    FlatCannon,
    /// Cannons on a high arc: range from height, and they clear crests.
    LobbedCannon,
}

#[derive(Clone, Copy, Debug)]
pub struct Firing {
    pub fire: Fire,
    pub range: f32,
}

/// Classify a weapon tower by where most of its damage comes from.
pub fn firing(profile: CombatProfile) -> Option<Firing> {
    (profile.dps > 0.0 && profile.range > 0.0).then_some(Firing {
        fire: if 2.0 * profile.lobbed_dps >= profile.dps {
            Fire::LobbedCannon
        } else if 2.0 * profile.ballistic_dps >= profile.dps {
            Fire::FlatCannon
        } else {
            Fire::Direct
        },
        range: profile.range,
    })
}

#[derive(Clone, Copy, Debug)]
pub struct Hilltop {
    pub point: Point,
    /// Height above the surrounding ring.
    pub prominence: f32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub enum StrongpointKind {
    Hilltop,
    Passage,
}

#[derive(Clone, Copy, Debug, Serialize)]
pub struct Strongpoint {
    pub point: Point,
    pub kind: StrongpointKind,
    /// Zero to one. Passages: score relative to the best passage. Hilltops:
    /// prominence over `FULL_PROMINENCE`, capped at one.
    pub quality: f32,
}

/// The most prominent buildable crowns, spread apart. On a plateau this picks
/// the rim, which is the part that overlooks the low ground.
pub fn hilltops(terrain: &Terrain) -> Vec<Hilltop> {
    let (width, height, _) = terrain.dimensions();
    let flat = Movement {
        max_slope: CROWN_SLOPE,
        max_depth: 0.0,
    };
    let ring: Vec<_> = (0..RING_SAMPLES)
        .map(|i| {
            let angle = std::f32::consts::TAU * i as f32 / RING_SAMPLES as f32;
            (RING_RADIUS * angle.cos(), RING_RADIUS * angle.sin())
        })
        .collect();
    let mut crowns: Vec<_> = (0..width * height)
        .filter(|&cell| terrain.passable(cell, flat))
        .filter_map(|cell| {
            let point = terrain.center(cell);
            let around: Vec<_> = ring
                .iter()
                .filter_map(|&(x, z)| {
                    terrain.height_at(Point {
                        x: point.x + x,
                        z: point.z + z,
                    })
                })
                .collect();
            // Too much of the ring off the map makes an edge look like a peak.
            if around.len() < RING_SAMPLES / 2 {
                return None;
            }
            let mean = around.iter().sum::<f32>() / around.len() as f32;
            let prominence = terrain.mean_height(cell) - mean;
            (prominence >= MIN_PROMINENCE).then_some(Hilltop { point, prominence })
        })
        .collect();
    // The sort is stable, so equal crowns keep their map order.
    crowns.sort_by(|a, b| b.prominence.total_cmp(&a.prominence));
    let mut kept: Vec<Hilltop> = Vec::new();
    for crown in crowns {
        if kept.len() == MAX_HILLTOPS {
            break;
        }
        if kept
            .iter()
            .all(|other| other.point.distance(crown.point) >= HILLTOP_SEPARATION)
        {
            kept.push(crown);
        }
    }
    kept
}

pub fn strongpoints(hilltops: &[Hilltop], passages: &[Chokepoint]) -> Vec<Strongpoint> {
    let best = passages.iter().map(|p| p.score).fold(0.0, f32::max);
    let hills = hilltops.iter().map(|hill| Strongpoint {
        point: hill.point,
        kind: StrongpointKind::Hilltop,
        quality: (hill.prominence / FULL_PROMINENCE).min(1.0),
    });
    let passes = passages.iter().map(|passage| Strongpoint {
        point: passage.center,
        kind: StrongpointKind::Passage,
        quality: if best > 0.0 {
            passage.score / best
        } else {
            0.0
        },
    });
    hills.chain(passes).collect()
}

/// What a strongpoint is worth now. It matters only while it stands between
/// something we hold (with its value) and the nearest expected enemy.
pub fn guard_value(
    strongpoint: Strongpoint,
    held: impl IntoIterator<Item = (Point, f32)>,
    enemies: &[Point],
) -> Option<f32> {
    let point = strongpoint.point;
    let enemy = enemies
        .iter()
        .copied()
        .min_by(|a, b| a.distance(point).total_cmp(&b.distance(point)))?;
    held.into_iter()
        .filter(|&(asset, _)| {
            (GUARD_NEAR..=GUARD_RANGE).contains(&point.distance(asset))
                && point.distance(enemy) < asset.distance(enemy)
        })
        .map(|(_, value)| value)
        .reduce(f32::max)
        .map(|value| GUARD_SHARE * strongpoint.quality * value)
}

/// The slot itself and two rings of alternatives around it.
pub fn offsets(origin: Point) -> impl Iterator<Item = Point> {
    let ring = |radius: f32| {
        (0..8).map(move |i| {
            let angle = std::f32::consts::TAU * i as f32 / 8.0;
            Point {
                x: origin.x + radius * angle.cos(),
                z: origin.z + radius * angle.sin(),
            }
        })
    };
    std::iter::once(origin).chain(ring(40.0)).chain(ring(80.0))
}

/// One tower to place: its template slot, the likely hostile position and, for
/// weapons that care about terrain, how it fires.
#[derive(Clone, Copy, Debug)]
pub struct Siting {
    pub origin: Point,
    pub threat: Point,
    pub firing: Option<Firing>,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct SiteScore {
    /// Fraction of range gained (or lost) to height.
    pub reach: f32,
    /// Share of the approach with a straight line of fire.
    pub clear: f32,
    /// How well a crest toward the enemy hides the tower, zero to one.
    pub cover: f32,
    pub total: f32,
}

/// Score a spot for the tower. Without terrain or a weapon, nearer the slot is
/// simply better.
pub fn site_score(terrain: Option<&Terrain>, siting: Siting, site: Point) -> SiteScore {
    let drift = site.distance(siting.origin) / SITING_RADIUS;
    let nearness = SiteScore {
        total: -0.05 * drift,
        ..SiteScore::default()
    };
    let span = site.distance(siting.threat);
    let (Some(terrain), Some(firing), true) = (terrain, siting.firing, span >= 1.0) else {
        return nearness;
    };
    let Some(here) = terrain.height_at(site) else {
        return nearness;
    };
    let toward = |distance: f32| Point {
        x: site.x + (siting.threat.x - site.x) * distance / span,
        z: site.z + (siting.threat.z - site.z) * distance / span,
    };
    let range = firing.range.min(MAX_SAMPLE_RANGE);
    let targets: Vec<_> = KILL_FRACTIONS
        .iter()
        .map(|fraction| toward(fraction * range))
        .filter_map(|point| Some((point, terrain.height_at(point)?)))
        .collect();
    let count = targets.len().max(1) as f32;
    let rise = if targets.is_empty() {
        0.0
    } else {
        here - targets.iter().map(|&(_, height)| height).sum::<f32>() / count
    };
    let reach = match firing.fire {
        Fire::FlatCannon | Fire::LobbedCannon => CANNON_HEIGHT_MOD * rise / firing.range,
        Fire::Direct => (firing.range.powi(2) - rise.powi(2)).max(0.0).sqrt() / firing.range - 1.0,
    };
    // Attackers below must spend range to shoot up at us.
    let standoff = (CANNON_HEIGHT_MOD * rise / ATTACKER_RANGE).clamp(-1.0, 1.0);
    let clear = if targets.is_empty() {
        1.0
    } else {
        targets
            .iter()
            .filter(|&&(point, height)| ray_clear(terrain, (site, here), (point, height)))
            .count() as f32
            / count
    };
    let (_, _, square) = terrain.dimensions();
    let steps = (CREST_FAR / square) as usize;
    let crest = (0..=steps)
        .map(|i| CREST_NEAR + i as f32 * square)
        .take_while(|&distance| distance <= CREST_FAR)
        .filter_map(|distance| terrain.height_at(toward(distance)))
        .fold(here, f32::max)
        - here;
    let cover = (crest / MUZZLE_HEIGHT).clamp(0.0, 1.0);
    // A tower firing flat must see its targets, so it favours a low crest it can
    // shoot over. A lobbing one arcs over a high crest and welcomes the shelter.
    // The total is in shares of weapon range, only for comparing spots: reach,
    // the weighted terms, and a little for making attackers shoot uphill.
    let (clear_weight, cover_weight) = match firing.fire {
        Fire::Direct | Fire::FlatCannon => (0.5, 0.15),
        Fire::LobbedCannon => (0.1, 0.25),
    };
    let mut score = SiteScore {
        reach,
        clear,
        cover,
        total: nearness.total,
    };
    score.total +=
        score.reach + clear_weight * score.clear + cover_weight * score.cover + 0.1 * standoff;
    score
}

/// Whether the ground stays below a straight shot from muzzle to target.
fn ray_clear(terrain: &Terrain, from: (Point, f32), to: (Point, f32)) -> bool {
    let (_, _, square) = terrain.dimensions();
    let steps = (from.0.distance(to.0) / square).ceil() as usize;
    let start = from.1 + MUZZLE_HEIGHT;
    let end = to.1 + TARGET_HEIGHT;
    (1..steps).all(|step| {
        let t = step as f32 / steps as f32;
        let point = Point {
            x: from.0.x + (to.0.x - from.0.x) * t,
            z: from.0.z + (to.0.z - from.0.z) * t,
        };
        terrain
            .height_at(point)
            .is_none_or(|ground| ground <= start + (end - start) * t)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A flat 1024 x 1024 map with round features of a given radius and height.
    fn ground(features: &[(f32, f32, f32, f32)]) -> Terrain {
        let heights: Vec<_> = (0..128 * 128)
            .map(|i| {
                let point = Point {
                    x: (i % 128) as f32 * 8.0 + 4.0,
                    z: (i / 128) as f32 * 8.0 + 4.0,
                };
                features
                    .iter()
                    .find(|&&(x, z, radius, _)| point.distance(Point { x, z }) <= radius)
                    .map_or(10.0, |&(_, _, _, height)| 10.0 + height)
            })
            .collect();
        Terrain::from_recoil(128, 128, &heights, &[0.0; 64 * 64]).unwrap()
    }

    const SITE: Point = Point { x: 264.0, z: 520.0 };

    fn score(terrain: &Terrain, fire: Fire) -> SiteScore {
        let siting = Siting {
            origin: SITE,
            threat: Point { x: 900.0, z: 520.0 },
            firing: Some(Firing { fire, range: 500.0 }),
        };
        site_score(Some(terrain), siting, SITE)
    }

    #[test]
    fn knolls_are_found_and_close_ones_merge() {
        assert!(hilltops(&ground(&[])).is_empty());
        let near = ground(&[(300.0, 500.0, 48.0, 60.0), (480.0, 500.0, 48.0, 50.0)]);
        assert_eq!(hilltops(&near).len(), 1);
        let apart = ground(&[(212.0, 500.0, 48.0, 50.0), (812.0, 500.0, 48.0, 90.0)]);
        let found = hilltops(&apart);
        assert_eq!(found.len(), 2);
        assert!(found[0].point.x > 700.0 && found[0].prominence > found[1].prominence);
    }

    #[test]
    fn cannons_gain_more_from_height_than_lasers_and_a_pit_is_worst() {
        let flat = ground(&[]);
        let hill = ground(&[(SITE.x, SITE.z, 64.0, 60.0)]);
        let pit = ground(&[(SITE.x, SITE.z, 64.0, -60.0)]);
        let gain = |fire| score(&hill, fire).total - score(&flat, fire).total;
        assert!(gain(Fire::LobbedCannon) > gain(Fire::Direct));
        assert!(gain(Fire::Direct) > 0.0);
        assert!(score(&pit, Fire::Direct).total < score(&flat, Fire::Direct).total);
    }

    #[test]
    fn a_low_crest_shelters_a_laser_and_a_high_one_blinds_it() {
        let flat = ground(&[]);
        let low = ground(&[(352.0, 520.0, 24.0, 12.0)]);
        let high = ground(&[(352.0, 520.0, 24.0, 60.0)]);
        let low_score = score(&low, Fire::Direct);
        assert!(low_score.cover > 0.0 && low_score.clear == 1.0);
        assert!(low_score.total > score(&flat, Fire::Direct).total);
        assert_eq!(score(&high, Fire::Direct).clear, 0.0);
        let shelter = |fire| score(&high, fire).total - score(&flat, fire).total;
        assert!(shelter(Fire::LobbedCannon) > 0.0);
        assert!(shelter(Fire::FlatCannon) < 0.0);
    }

    #[test]
    fn a_strongpoint_counts_only_in_front_of_something_held() {
        let at = |x| Strongpoint {
            point: Point { x, z: 0.0 },
            kind: StrongpointKind::Hilltop,
            quality: 0.5,
        };
        let held = [(Point { x: 0.0, z: 0.0 }, 1.0)];
        let enemy = [Point { x: 3_000.0, z: 0.0 }];
        assert_eq!(guard_value(at(400.0), held, &enemy), Some(0.3));
        for x in [-400.0, 100.0, 800.0] {
            assert_eq!(guard_value(at(x), held, &enemy), None);
        }
    }
}
