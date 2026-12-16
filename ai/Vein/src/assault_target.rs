//! Economic objectives for Survey's assaults.

use crate::native::UnitId;
use crate::strategy::{Cluster, Deposit, EnemyStartBox, Point};
use std::collections::{BTreeMap, BTreeSet};

const ECONOMY_RADIUS: f32 = 360.0;
const EXPECTED_SEARCH_RADIUS: f32 = 1_500.0;

fn inside(area: EnemyStartBox, point: Point) -> bool {
    (area.min.x..=area.max.x).contains(&point.x) && (area.min.z..=area.max.z).contains(&point.z)
}

#[derive(Clone, Copy, Debug)]
pub struct EconomyAsset {
    pub unit: UnitId,
    pub point: Point,
    /// Economic value expressed in metal equivalents by the caller.
    pub value: f32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TargetSource {
    KnownEconomy,
    StartBox,
    ExpectedStart,
    WiderSearch,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Probe {
    Deposit { cluster: usize, deposit: usize },
    BoxCenter(usize),
    ExpectedStart(usize),
    Sector(usize),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct AssaultTarget {
    pub point: Point,
    pub unit: Option<UnitId>,
    pub probe: Option<Probe>,
    /// Observed economic value for a known objective and metal income for a prospect.
    pub value: f32,
    pub source: TargetSource,
}

/// Borrow the current observation and map. Copying this view copies only
/// references and scalar values, leaving the potentially large map in place.
#[derive(Clone, Copy)]
pub struct TargetSearch<'a> {
    pub assets: &'a [EconomyAsset],
    pub base_known: bool,
    pub starts: &'a [EnemyStartBox],
    pub expected: &'a [Point],
    pub clusters: &'a [Cluster],
    pub deposits: &'a [Deposit],
    pub origin: Point,
    pub scouted: &'a BTreeSet<Probe>,
    pub active: Option<Probe>,
}

fn economy_cell(point: Point) -> (i32, i32) {
    (
        (point.x / ECONOMY_RADIUS).floor() as i32,
        (point.z / ECONOMY_RADIUS).floor() as i32,
    )
}

/// Find the highest-value concentration of enemy economic units within a
/// local strike area. Keep the area's value separate from the individual
/// structure that supplies its attack order. Ineligible structures still
/// add value to the area if the squad can attack at least one asset there.
pub fn find_juicy_target(
    assets: &[EconomyAsset],
    origin: Point,
    eligible: impl Fn(&EconomyAsset) -> bool,
) -> Option<AssaultTarget> {
    let mut cells: BTreeMap<_, Vec<(&EconomyAsset, bool)>> = BTreeMap::new();
    for asset in assets.iter().filter(|asset| {
        asset.point.x.is_finite()
            && asset.point.z.is_finite()
            && asset.value.is_finite()
            && asset.value > 0.0
    }) {
        cells
            .entry(economy_cell(asset.point))
            .or_default()
            .push((asset, eligible(asset)));
    }

    let mut best: Option<AssaultTarget> = None;
    for (&(x, z), seeds) in &cells {
        let nearby: Vec<_> = (-1..=1)
            .flat_map(|dx| (-1..=1).map(move |dz| (x.saturating_add(dx), z.saturating_add(dz))))
            .filter_map(|cell| cells.get(&cell))
            .flatten()
            .collect();
        for &(seed, _) in seeds {
            let mut value = 0.0;
            let mut primary: Option<&EconomyAsset> = None;
            for &&(asset, viable) in &nearby {
                let dx = seed.point.x - asset.point.x;
                let dz = seed.point.z - asset.point.z;
                if dx * dx + dz * dz > ECONOMY_RADIUS * ECONOMY_RADIUS {
                    continue;
                }
                value += asset.value;
                if viable
                    && primary.is_none_or(|primary| {
                        asset.value > primary.value
                            || (asset.value == primary.value
                                && (asset.point.distance(origin), asset.unit)
                                    < (primary.point.distance(origin), primary.unit))
                    })
                {
                    primary = Some(asset);
                }
            }
            let Some(primary) = primary else { continue };
            let target = AssaultTarget {
                point: primary.point,
                unit: Some(primary.unit),
                probe: None,
                value,
                source: TargetSource::KnownEconomy,
            };
            if best.is_none_or(|prior| {
                target.value > prior.value
                    || (target.value == prior.value
                        && (target.point.distance(origin), target.unit)
                            < (prior.point.distance(origin), prior.unit))
            }) {
                best = Some(target);
            }
        }
    }
    best
}

fn search_prospects(
    search: &TargetSearch<'_>,
    eligible: impl Fn(Point, TargetSource) -> bool,
) -> Option<AssaultTarget> {
    let has_boxes = !search.starts.is_empty();
    let source = if has_boxes {
        TargetSource::StartBox
    } else {
        TargetSource::ExpectedStart
    };
    let in_search_area = |point| {
        if has_boxes {
            search.starts.iter().any(|&area| inside(area, point))
        } else {
            search
                .expected
                .iter()
                .any(|&start| start.distance(point) <= EXPECTED_SEARCH_RADIUS)
        }
    };
    let target = |probe, point, value| AssaultTarget {
        point,
        unit: None,
        probe: Some(probe),
        value,
        source,
    };
    let unchecked = |probe, point| !search.scouted.contains(&probe) && eligible(point, source);
    let active = |probe| search.active == Some(probe);
    // Keep working a promising field until all its reachable deposits have
    // been checked. Seeing one spot doesn't reduce the field's original rank.
    let best = search
        .clusters
        .iter()
        .enumerate()
        .filter_map(|(cluster_id, cluster)| {
            let mut income = 0.0;
            let (probe, spot) = cluster
                .deposits
                .iter()
                .filter_map(|&deposit| {
                    let spot = search.deposits.get(deposit)?;
                    in_search_area(spot.point).then_some((
                        Probe::Deposit {
                            cluster: cluster_id,
                            deposit,
                        },
                        spot,
                    ))
                })
                .inspect(|(_, spot)| income += spot.income)
                .filter(|&(probe, spot)| unchecked(probe, spot.point))
                .max_by(|&(a, first), &(b, second)| {
                    active(a)
                        .cmp(&active(b))
                        .then_with(|| first.income.total_cmp(&second.income))
                        .then_with(|| {
                            second
                                .point
                                .distance(search.origin)
                                .total_cmp(&first.point.distance(search.origin))
                        })
                })?;
            let score = cluster.quality * (income / cluster.income.max(f32::EPSILON));
            Some((probe, score, income, spot.point))
        })
        .max_by(|&(a, a_score, a_income, _), &(b, b_score, b_income, _)| {
            active(a)
                .cmp(&active(b))
                .then_with(|| a_score.total_cmp(&b_score))
                .then_with(|| a_income.total_cmp(&b_income))
                .then_with(|| b.cmp(&a))
        })
        .map(|(probe, _, income, point)| target(probe, point, income));
    best.or_else(|| {
        search
            .starts
            .iter()
            .enumerate()
            .map(|(index, area)| {
                (
                    Probe::BoxCenter(index),
                    Point {
                        x: (area.min.x + area.max.x) * 0.5,
                        z: (area.min.z + area.max.z) * 0.5,
                    },
                )
            })
            .chain(
                search
                    .expected
                    .iter()
                    .copied()
                    .enumerate()
                    .filter_map(|(index, point)| {
                        (!has_boxes).then_some((Probe::ExpectedStart(index), point))
                    }),
            )
            .filter(|&(probe, point)| unchecked(probe, point))
            .min_by(|&(a, first), &(b, second)| {
                active(b).cmp(&active(a)).then_with(|| {
                    first
                        .distance(search.origin)
                        .total_cmp(&second.distance(search.origin))
                })
            })
            .map(|(probe, point)| target(probe, point, 0.0))
    })
}

/// A public start box is a search area. Only observed economy groups produce
/// a concrete target unit.
pub fn select_assault_target(
    search: TargetSearch<'_>,
    reachable: impl Fn(Point, TargetSource) -> bool,
    attackable: impl Fn(&EconomyAsset) -> bool,
) -> Option<AssaultTarget> {
    if search.base_known {
        if let Some(target) = find_juicy_target(search.assets, search.origin, attackable) {
            return Some(target);
        }
    }
    search_prospects(&search, reachable)
}

/// Precompute a bounded second search for asymmetric spawns. First check
/// the two axis reflections of our own start. The original prediction is
/// usually a 180-degree rotation, which is wrong on some multiplayer maps.
/// Then inspect the richest deposit in each remaining map sector. Empty
/// sectors still get one check, including maps with no usable metal.
pub fn wider_search(home: Point, size: Point, deposits: &[Deposit]) -> Vec<Point> {
    const SIDE: usize = 5;
    let mut points = Vec::with_capacity(2 + SIDE * SIDE);
    let mut add = |point: Point| {
        if point.on_map(size)
            && home.distance(point) > 800.0
            && points.iter().all(|&other| point.distance(other) > 320.0)
        {
            points.push(point);
        }
    };
    add(Point {
        x: size.x - home.x,
        z: home.z,
    });
    add(Point {
        x: home.x,
        z: size.z - home.z,
    });

    let mut best: [Option<Deposit>; SIDE * SIDE] = [None; SIDE * SIDE];
    let cell_x = size.x / SIDE as f32;
    let cell_z = size.z / SIDE as f32;
    for &deposit in deposits.iter().filter(|spot| spot.point.on_map(size)) {
        let x = ((deposit.point.x / cell_x) as usize).min(SIDE - 1);
        let z = ((deposit.point.z / cell_z) as usize).min(SIDE - 1);
        let slot = &mut best[z * SIDE + x];
        if slot.is_none_or(|old| deposit.income > old.income) {
            *slot = Some(deposit);
        }
    }
    for (index, candidate) in best.into_iter().enumerate() {
        add(candidate.map_or_else(
            || Point {
                x: (0.5 + (index % SIDE) as f32) * cell_x,
                z: (0.5 + (index / SIDE) as f32) * cell_z,
            },
            |spot| spot.point,
        ));
    }
    // A single rich field can hide another developed site in the same
    // sector. Check the remaining deposits after the broad sweep. Sample
    // at most 256 extra sites even on continuous metal maps.
    let stride = deposits.len().div_ceil(256).max(1);
    for spot in deposits.iter().step_by(stride) {
        add(spot.point);
    }
    points
}

/// After all reachable start probes have been checked, follow any observed
/// economy. Otherwise spread squads across the remaining search points.
/// Preserve the active probe so a new scout cannot redirect a moving squad.
pub fn continue_search(
    search: TargetSearch<'_>,
    sectors: &[Point],
    squad: u32,
    eligible: impl Fn(Point) -> bool,
    attackable: impl Fn(&EconomyAsset) -> bool,
) -> Option<AssaultTarget> {
    if !search.base_known {
        if let Some(target) = find_juicy_target(search.assets, search.origin, attackable) {
            return Some(target);
        }
    }
    let objective = |index: usize, point: Point| AssaultTarget {
        point,
        unit: None,
        probe: Some(Probe::Sector(index)),
        value: 0.0,
        source: TargetSource::WiderSearch,
    };
    // Check the current assignment by index so a late probe does not
    // require a full rescan every time its squad refreshes.
    if let Some(probe @ Probe::Sector(index)) = search.active {
        if let Some(&point) = sectors.get(index) {
            if !search.scouted.contains(&probe) && eligible(point) {
                return Some(objective(index, point));
            }
        }
    }
    let choices: Vec<_> = sectors
        .iter()
        .copied()
        .enumerate()
        .filter(|&(i, point)| !search.scouted.contains(&Probe::Sector(i)) && eligible(point))
        .take(4)
        .map(|(i, point)| objective(i, point))
        .collect();
    let spread = choices.len();
    (spread > 0).then(|| choices[squad.saturating_sub(1) as usize % spread])
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::strategy::{ExtractorCost, clusters};

    fn point(x: f32, z: f32) -> Point {
        Point { x, z }
    }

    #[test]
    fn richest_local_economy_wins_over_a_costlier_isolated_unit() {
        let assets = [
            EconomyAsset {
                unit: 1,
                point: point(100.0, 100.0),
                value: 120.0,
            },
            EconomyAsset {
                unit: 2,
                point: point(750.0, 800.0),
                value: 65.0,
            },
            EconomyAsset {
                unit: 3,
                point: point(850.0, 800.0),
                value: 70.0,
            },
        ];
        let target = find_juicy_target(&assets, point(0.0, 0.0), |_| true).unwrap();
        assert_eq!(target.unit, Some(3));
        assert_eq!(target.value, 135.0);
        assert_eq!(target.point, assets[2].point);
        let alternate = find_juicy_target(&assets, point(0.0, 0.0), |asset| {
            asset.unit != assets[2].unit
        })
        .unwrap();
        assert_eq!(alternate.unit, Some(2));
        assert_eq!(alternate.value, 135.0);
    }

    #[test]
    fn searches_a_valid_start_box_before_enemy_economy_is_known() {
        let assets = [EconomyAsset {
            unit: 7,
            point: point(50.0, 50.0),
            value: 700.0,
        }];
        let spots = [
            Deposit {
                point: point(600.0, 600.0),
                income: 3.0,
            },
            Deposit {
                point: point(620.0, 600.0),
                income: 4.0,
            },
            Deposit {
                point: point(1_200.0, 1_200.0),
                income: 8.0,
            },
        ];
        let fields = clusters(
            &spots,
            520.0,
            ExtractorCost {
                metal: 50.0,
                energy: 500.0,
                build_seconds: 6.0,
                speed: 36.0,
            },
        );
        let search = |known, eligible: fn(Point, TargetSource) -> bool| {
            select_assault_target(
                TargetSearch {
                    assets: &assets,
                    base_known: known,
                    starts: &[EnemyStartBox {
                        min: point(500.0, 500.0),
                        max: point(800.0, 800.0),
                    }],
                    expected: &[],
                    clusters: &fields,
                    deposits: &spots,
                    origin: point(0.0, 0.0),
                    scouted: &BTreeSet::new(),
                    active: None,
                },
                eligible,
                |asset| eligible(asset.point, TargetSource::KnownEconomy),
            )
            .unwrap()
        };
        let probe = search(false, |_, _| true);
        assert_eq!(probe.source, TargetSource::StartBox);
        assert_eq!(probe.unit, None);
        assert_eq!(probe.point, spots[1].point);
        assert_eq!(probe.value, 7.0);
        assert_eq!(
            search(true, |_, source| source == TargetSource::KnownEconomy).unit,
            Some(7)
        );
        assert_eq!(
            search(false, |point, _| point.x != 620.0).point,
            spots[0].point
        );
    }

    #[test]
    fn empty_fields_are_checked_in_quality_order_for_boxes_and_inferred_starts() {
        let spots = [
            Deposit {
                point: point(1_000.0, 900.0),
                income: 8.0,
            },
            Deposit {
                point: point(1_120.0, 900.0),
                income: 7.0,
            },
            Deposit {
                point: point(2_000.0, 900.0),
                income: 4.0,
            },
            Deposit {
                point: point(2_700.0, 900.0),
                income: 1.0,
            },
            Deposit {
                point: point(4_000.0, 900.0),
                income: 20.0,
            },
        ];
        let fields = clusters(
            &spots,
            520.0,
            ExtractorCost {
                metal: 50.0,
                energy: 500.0,
                build_seconds: 6.0,
                speed: 36.0,
            },
        );
        let box_area = [EnemyStartBox {
            min: point(800.0, 800.0),
            max: point(3_000.0, 1_000.0),
        }];
        for starts in [box_area.as_slice(), &[]] {
            let mut scouted = BTreeSet::new();
            let select = |scouted: &BTreeSet<Probe>, active, origin| {
                select_assault_target(
                    TargetSearch {
                        assets: &[],
                        base_known: false,
                        starts,
                        expected: &[spots[2].point],
                        clusters: &fields,
                        deposits: &spots,
                        origin,
                        scouted,
                        active,
                    },
                    |_, _| true,
                    |_| true,
                )
                .unwrap()
            };
            let first = select(&scouted, None, spots[3].point);
            assert_eq!(first.point, spots[0].point);
            let first_probe = first.probe.unwrap();
            assert_eq!(
                select(&scouted, Some(first_probe), spots[2].point).probe,
                Some(first_probe)
            );
            scouted.insert(first_probe);
            for spot in &spots[1..4] {
                let next = select(&scouted, Some(first_probe), spots[3].point);
                assert_eq!(next.point, spot.point);
                scouted.insert(next.probe.unwrap());
            }
            assert!(!matches!(
                select(&scouted, None, spots[2].point).probe,
                Some(Probe::Deposit { .. })
            ));
        }
    }

    #[test]
    fn expected_start_search_does_not_scout_distant_friendly_fields() {
        let spots = [
            Deposit {
                point: point(400.0, 500.0),
                income: 6.0,
            },
            Deposit {
                point: point(3_000.0, 2_800.0),
                income: 1.0,
            },
        ];
        let fields = clusters(
            &spots,
            520.0,
            ExtractorCost {
                metal: 50.0,
                energy: 500.0,
                build_seconds: 6.0,
                speed: 36.0,
            },
        );
        let search = TargetSearch {
            assets: &[],
            base_known: false,
            starts: &[],
            expected: &[point(3_200.0, 3_200.0)],
            clusters: &fields,
            deposits: &spots,
            origin: point(200.0, 500.0),
            scouted: &BTreeSet::new(),
            active: None,
        };
        assert!(select_assault_target(search, |point, _| point.x < 1000.0, |_| true).is_none());
    }

    #[test]
    fn a_sector_with_two_distant_deposits_is_not_exhausted_after_the_richest() {
        let poor = Deposit {
            point: point(4100.0, 4100.0),
            income: 1.0,
        };
        let rich = Deposit {
            point: point(5100.0, 5100.0),
            income: 4.0,
        };
        let probes = wider_search(
            point(100.0, 100.0),
            point(10_000.0, 10_000.0),
            &[poor, rich],
        );
        let first = probes.iter().position(|&p| p == rich.point).unwrap();
        let second = probes.iter().position(|&p| p == poor.point).unwrap();
        assert!(first < second);
        assert_eq!(probes.iter().filter(|&&p| p == rich.point).count(), 1);
    }

    #[test]
    fn wider_search_keeps_assignments_stable_and_splits_mirror_starts() {
        let home = point(800.0, 900.0);
        let sectors = wider_search(home, point(6400.0, 5200.0), &[]);
        assert_eq!(sectors[0], point(5600.0, 900.0));
        assert_eq!(sectors[1], point(800.0, 4300.0));
        assert!(sectors.iter().all(|&p| p.distance(home) > 800.0));
        let cleared = BTreeSet::from([Probe::ExpectedStart(0)]);
        let search = TargetSearch {
            assets: &[],
            base_known: false,
            starts: &[],
            expected: &[point(5600.0, 4300.0)],
            clusters: &[],
            deposits: &[],
            origin: home,
            scouted: &cleared,
            active: None,
        };
        assert!(select_assault_target(search, |_, _| true, |_| true).is_none());
        let first = continue_search(search, &sectors, 1, |_| true, |_| true).unwrap();
        let second = continue_search(search, &sectors, 2, |_| true, |_| true).unwrap();
        assert_ne!(first.probe, second.probe);
        let underway = TargetSearch {
            active: second.probe,
            ..search
        };
        assert_eq!(
            continue_search(underway, &sectors, 1, |_| true, |_| true),
            Some(second)
        );
        assert!(continue_search(search, &sectors, 1, |_| false, |_| true).is_none());
    }
}
