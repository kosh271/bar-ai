//! Metal economics, opening risk and public start-script information. These
//! functions rely only on their arguments, so they can run in unit tests without
//! loading Recoil.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Serialize)]
pub struct Point {
    pub x: f32,
    pub z: f32,
}

impl Point {
    pub fn distance(self, other: Self) -> f32 {
        (self.x - other.x).hypot(self.z - other.z)
    }

    pub fn on_map(self, size: Self) -> bool {
        (0.0..size.x).contains(&self.x) && (0.0..size.z).contains(&self.z)
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Deposit {
    pub point: Point,
    pub income: f32,
}

#[derive(Clone, Copy)]
pub struct ExtractorCost {
    pub metal: f32,
    pub energy: f32,
    pub build_seconds: f32,
    pub speed: f32,
}

#[derive(Debug)]
pub struct Cluster {
    pub deposits: Vec<usize>,
    pub center: Point,
    pub income: f32,
    pub width: f32,
    pub metal: f32,
    pub energy: f32,
    pub worker_seconds: f32,
    pub quality: f32,
}

impl Cluster {
    fn evaluate(
        members: Vec<usize>,
        deposits: &[Deposit],
        limit: f32,
        cost: ExtractorCost,
    ) -> Self {
        let count = members.len() as f32;
        let mut center = Point { x: 0.0, z: 0.0 };
        let mut income = 0.0;
        let mut width: f32 = 0.0;
        for (i, &index) in members.iter().enumerate() {
            let deposit = deposits[index];
            center.x += deposit.point.x / count;
            center.z += deposit.point.z / count;
            income += deposit.income;
            for &other in &members[..i] {
                width = width.max(deposit.point.distance(deposits[other].point));
            }
        }

        let mut remaining = members.clone();
        let mut position = center;
        let mut travel = 0.0;
        while let Some((index, distance)) = remaining
            .iter()
            .map(|&index| (index, position.distance(deposits[index].point)))
            .min_by(|left, right| left.1.total_cmp(&right.1))
        {
            travel += distance;
            position = deposits[index].point;
            remaining.retain(|&item| item != index);
        }
        let metal = count * cost.metal;
        let energy = count * cost.energy;
        let worker_seconds = count * cost.build_seconds + travel / cost.speed.max(1.0);
        let investment = (metal + energy / 60.0 + 2.0 * worker_seconds).max(1.0);
        let quality = (income / investment) * (income / count) / (1.0 + width / limit);
        Self {
            deposits: members,
            center,
            income,
            width,
            metal,
            energy,
            worker_seconds,
            quality,
        }
    }
}

/// Process deposits in stable map order and join the closest group whose entire
/// diameter stays within the limit. Store survey indices so every planner can
/// refer to a deposit without copying or reordering it.
pub fn clusters(deposits: &[Deposit], limit: f32, cost: ExtractorCost) -> Vec<Cluster> {
    let mut indices: Vec<_> = (0..deposits.len()).collect();
    indices.sort_by(|&a, &b| {
        let (a, b) = (deposits[a].point, deposits[b].point);
        a.x.total_cmp(&b.x).then_with(|| a.z.total_cmp(&b.z))
    });
    let mut groups: Vec<Vec<usize>> = Vec::new();
    for index in indices {
        let point = deposits[index].point;
        // Every pair must be within the limit. A chain of spots cannot join distant fields.
        let closest = groups
            .iter()
            .enumerate()
            .filter_map(|(group, members)| {
                let longest = members
                    .iter()
                    .map(|&other| point.distance(deposits[other].point))
                    .fold(0.0, f32::max);
                (longest <= limit).then_some((group, longest))
            })
            .min_by(|left, right| left.1.total_cmp(&right.1));
        if let Some((group, _)) = closest {
            groups[group].push(index);
        } else {
            groups.push(vec![index]);
        }
    }
    groups
        .into_iter()
        .map(|members| Cluster::evaluate(members, deposits, limit, cost))
        .collect()
}

/// Associate an extractor with the closest deposit, even when the game
/// snaps a building off-center. Like occupied_deposits, this uses the
/// survey's X ordering. Ties go to the lower survey index.
pub fn nearest_deposit(spots: &[Deposit], point: Point, tolerance: f32) -> Option<usize> {
    let first = spots.partition_point(|spot| spot.point.x < point.x - tolerance);
    spots
        .iter()
        .enumerate()
        .skip(first)
        .take_while(|(_, spot)| spot.point.x <= point.x + tolerance)
        .filter_map(|(index, spot)| {
            let distance = point.distance(spot.point);
            (distance <= tolerance).then_some((index, distance))
        })
        .min_by(|a, b| a.1.total_cmp(&b.1).then_with(|| a.0.cmp(&b.0)))
        .map(|(index, _)| index)
}

/// Mark metal deposits covered by allied extractors, once per observation.
/// `spots` must be sorted by X, as guaranteed by Native::deposits. Binary
/// search limits each circular test to a narrow vertical strip. A
/// boolean vector then answers all builders' occupancy queries by index.
pub fn occupied_deposits(spots: &[Deposit], extractors: &[Point], radius: f32) -> Vec<bool> {
    let mut occupied = vec![false; spots.len()];
    for &point in extractors {
        let first = spots.partition_point(|spot| spot.point.x < point.x - radius);
        for (i, spot) in spots.iter().enumerate().skip(first) {
            if spot.point.x > point.x + radius {
                break;
            }
            if point.distance(spot.point) < radius {
                occupied[i] = true;
            }
        }
    }
    occupied
}

/// Distance to the nearest prediction or observation. An empty set yields
/// infinity, which the distance policy treats as a distant start.
pub fn hostile_distance(point: Point, hostiles: &[Point]) -> f32 {
    hostiles
        .iter()
        .map(|&hostile| point.distance(hostile))
        .fold(f32::INFINITY, f32::min)
}

/// Apply distance and risk to intrinsic field quality. Constructors prefer a safe
/// route while the commander can take on a contested field.
pub fn cluster_priority(
    cluster: &Cluster,
    origin: Point,
    hostiles: &[Point],
    commander: bool,
) -> f32 {
    let risk = 1.0 - (hostile_distance(cluster.center, hostiles) / 2_400.0).min(1.0);
    let safety = if commander {
        1.0 + 0.65 * risk
    } else {
        1.0 - 0.75 * risk
    };
    cluster.quality * safety / (1.0 + origin.distance(cluster.center) / 520.0).powi(2)
}

#[derive(Debug)]
pub struct Strategy {
    pub tech_slope: f32,
    pub tech_frame: i32,
    pub tech_metal_fraction: f32,
    pub expansion_range: f32,
    pub combat_target: usize,
    pub defense_target: usize,
}

impl Strategy {
    /// Interpolate between nearby and distant opponents. More time before contact
    /// permits earlier technology and a wider expansion radius.
    pub fn from_distance(distance: f32) -> Self {
        let tech_slope = ((distance - 650.0) / (3_200.0 - 650.0)).clamp(0.0, 1.0);
        let military = 1.0 - tech_slope;
        Self {
            tech_slope,
            tech_frame: (4.0 * 1_800.0 + military * 7.0 * 1_800.0) as i32,
            tech_metal_fraction: 0.35 + military * 0.35,
            expansion_range: 1_350.0 + tech_slope * 2_000.0,
            combat_target: 2 + (military * 8.0).round() as usize,
            defense_target: (military * 3.0).round() as usize,
        }
    }
}

fn skip_tdf_layout(mut text: &str) -> Option<&str> {
    loop {
        text = text.trim_start();
        if let Some(line) = text.strip_prefix("//") {
            text = line.split_once('\n').map_or("", |(_, rest)| rest);
        } else if let Some(comment) = text.strip_prefix("/*") {
            text = comment.split_once("*/")?.1;
        } else {
            return Some(text);
        }
    }
}

fn start_sections(mut text: &str) -> Option<BTreeMap<&str, BTreeMap<&str, &str>>> {
    let mut stack = Vec::new();
    let mut sections = BTreeMap::new();
    loop {
        text = skip_tdf_layout(text)?;
        let target = match stack.as_slice() {
            ["game"] => Some("game"),
            ["game", name] => Some(*name),
            _ => None,
        };
        if text.is_empty() {
            return stack.is_empty().then_some(sections);
        }
        if let Some(header) = text.strip_prefix('[') {
            let (name, rest) = header.split_once(']')?;
            stack.push(name.trim());
            text = skip_tdf_layout(rest)?.strip_prefix('{')?;
        } else if let Some(rest) = text.strip_prefix('}') {
            stack.pop()?;
            text = rest;
        } else {
            let (key, rest) = text.split_once('=')?;
            let rest = rest.trim_start();
            let (value, tail) = if let Some(quoted) = rest.strip_prefix('"') {
                let (value, tail) = quoted.split_once('"')?;
                (value, tail.trim_start().strip_prefix(';')?)
            } else {
                rest.split_once(';')?
            };
            if let Some(section) = target {
                sections
                    .entry(section)
                    .or_insert_with(BTreeMap::new)
                    .insert(key.trim(), value.trim());
            }
            text = tail.trim_start_matches(';');
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct EnemyStartBox {
    pub min: Point,
    pub max: Point,
}

fn parse_enemy_box(entries: &BTreeMap<&str, &str>, size: Point) -> Option<EnemyStartBox> {
    let number = |key| entries.get(key)?.parse::<f32>().ok();
    let (left, right) = (number("startrectleft")?, number("startrectright")?);
    let (top, bottom) = (number("startrecttop")?, number("startrectbottom")?);
    (0.0 <= left
        && left < right
        && right <= 1.0
        && 0.0 <= top
        && top < bottom
        && bottom <= 1.0
        && (left > 0.0 || right < 1.0 || top > 0.0 || bottom < 1.0))
        .then_some(EnemyStartBox {
            min: Point {
                x: left * size.x,
                z: top * size.z,
            },
            max: Point {
                x: right * size.x,
                z: bottom * size.z,
            },
        })
}

pub fn enemy_start_boxes(
    script: &str,
    opposing: impl Fn(i32) -> bool,
    size: Point,
) -> Vec<EnemyStartBox> {
    start_sections(&script.to_ascii_lowercase())
        .unwrap_or_default()
        .into_iter()
        .filter_map(|(name, entries)| {
            let ally = name.strip_prefix("allyteam")?.parse().ok()?;
            opposing(ally)
                .then(|| parse_enemy_box(&entries, size))
                .flatten()
        })
        .collect()
}

pub fn starting_hostiles(
    script: &str,
    opposing: impl Fn(i32) -> bool,
    origin: Point,
    size: Point,
) -> Vec<Point> {
    let normalized = script.to_ascii_lowercase();
    let sections = start_sections(&normalized).unwrap_or_default();
    let choose_before_game = sections
        .get("game")
        .and_then(|values| values.get("startpostype"))
        .is_some_and(|&value| value == "3");
    let mut starts = Vec::new();
    let mut boxes = Vec::new();
    for (name, entries) in sections {
        let number = |key| entries.get(key)?.parse::<f32>().ok();
        if let Some(ally) = name
            .trim()
            .strip_prefix("allyteam")
            .and_then(|s| s.parse().ok())
        {
            if opposing(ally) {
                if let Some(bounds) = parse_enemy_box(&entries, size) {
                    boxes.push(Point {
                        x: (bounds.min.x + bounds.max.x) * 0.5,
                        z: (bounds.min.z + bounds.max.z) * 0.5,
                    });
                }
            }
        } else if name
            .trim()
            .strip_prefix("team")
            .is_some_and(|s| s.parse::<i32>().is_ok())
        {
            if let (Some(ally), Some(x), Some(z)) =
                (number("allyteam"), number("startposx"), number("startposz"))
            {
                if opposing(ally as i32) {
                    starts.push(Point { x, z });
                }
            }
        }
    }
    if choose_before_game {
        starts.retain(|p| p.on_map(size));
        if !starts.is_empty() {
            return starts;
        }
    }
    boxes.retain(|p| p.on_map(size));
    if boxes.is_empty() {
        boxes.push(Point {
            x: size.x - origin.x,
            z: size.z - origin.z,
        });
    }
    boxes
}

#[cfg(test)]
mod tests {
    use super::*;

    const COST: ExtractorCost = ExtractorCost {
        metal: 50.0,
        energy: 500.0,
        build_seconds: 6.0,
        speed: 36.0,
    };

    fn spot(x: f32, z: f32, income: f32) -> Deposit {
        Deposit {
            point: Point { x, z },
            income,
        }
    }

    #[test]
    fn rich_tight_cluster_beats_equal_total_income_thinly_spread() {
        let fields = clusters(
            &[
                spot(100.0, 100.0, 3.0),
                spot(180.0, 100.0, 3.0),
                spot(1_000.0, 100.0, 1.5),
                spot(1_100.0, 100.0, 1.5),
                spot(1_300.0, 100.0, 1.5),
                spot(1_470.0, 100.0, 1.5),
            ],
            520.0,
            COST,
        );
        let [rich, poor] = fields.as_slice() else {
            panic!("expected two clusters");
        };
        assert_eq!(rich.income, poor.income);
        assert_eq!((rich.metal, rich.energy), (100.0, 1_000.0));
        assert_eq!((poor.metal, poor.energy), (200.0, 2_000.0));
        assert!(rich.width < poor.width);
        assert!(rich.worker_seconds < poor.worker_seconds);
        assert!(rich.quality > poor.quality);
    }

    #[test]
    fn cluster_width_does_not_grow_by_chaining_deposits() {
        let fields = clusters(
            &[
                spot(0.0, 0.0, 2.0),
                spot(450.0, 0.0, 2.0),
                spot(900.0, 0.0, 2.0),
            ],
            520.0,
            COST,
        );
        assert_eq!(fields.len(), 2);
        assert!(fields.iter().all(|field| field.width <= 520.0));
    }

    #[test]
    fn constructor_and_commander_rank_equal_clusters_in_opposite_risk_order() {
        let fields = clusters(
            &[spot(400.0, 0.0, 2.0), spot(1_600.0, 0.0, 2.0)],
            520.0,
            COST,
        );
        let hostiles = [Point { x: 2_000.0, z: 0.0 }];
        let origin = Point { x: 1_000.0, z: 0.0 };
        let rating =
            |i: usize, commander| cluster_priority(&fields[i], origin, &hostiles, commander);
        assert!(rating(0, false) > rating(1, false));
        assert!(rating(0, true) < rating(1, true));
    }

    #[test]
    fn close_hostiles_shift_investment_from_tech_and_expansion_to_military() {
        let near = Strategy::from_distance(700.0);
        let far = Strategy::from_distance(3_100.0);
        assert!(near.tech_slope < far.tech_slope);
        assert!(near.tech_frame > far.tech_frame);
        assert!(near.tech_metal_fraction > far.tech_metal_fraction);
        assert!(near.expansion_range < far.expansion_range);
        assert!(near.combat_target > far.combat_target);
        assert!(near.defense_target > far.defense_target);
    }

    #[test]
    fn public_start_data_is_preferred_to_map_symmetry() {
        let origin = Point { x: 100.0, z: 300.0 };
        let size = Point {
            x: 2_000.0,
            z: 1_000.0,
        };
        let script = "[GAME]{
            [TEAM0]{AllyTeam=0; StartPosX=100; StartPosZ=300;}
            [TEAM1]{AllyTeam=1; StartPosX=200; StartPosZ=400;}
            [ALLYTEAM1]{StartRectLeft=0.2; StartRectRight=0.4; StartRectTop=0.3; StartRectBottom=0.5;}
            StartPosType=3;
        }";
        assert_eq!(
            starting_hostiles(script, |ally| ally == 1, origin, size),
            [Point { x: 200.0, z: 400.0 }]
        );
        let boxes = script.replace("StartPosType=3", "StartPosType=2");
        let points = starting_hostiles(&boxes, |ally| ally == 1, origin, size);
        assert!(points[0].distance(Point { x: 600.0, z: 400.0 }) < 0.1);
        assert_eq!(
            starting_hostiles("", |_| false, origin, size),
            [Point {
                x: 1_900.0,
                z: 700.0
            }]
        );
    }

    #[test]
    fn start_fields_survive_comments_and_nested_sections() {
        let script = r#"
            [Game] {
                // An example [Team99] { StartPosX=0; }
                [Team1] {
                    AllyTeam=1;
                    [CustomParams] { note="a [section] }; // still a value"; }
                    StartPosX=200; StartPosZ=400;
                }
                [AllyTeam1] {
                    [Settings] { StartRectLeft=0.80; }
                    StartRectLeft=0.20; /* old layout: StartRectRight=1; } */
                    StartRectRight=0.40; StartRectTop=0.30; StartRectBottom=0.50;
                }
                StartPosType=3;
            }
        "#;
        let origin = Point { x: 100.0, z: 300.0 };
        let size = Point {
            x: 2_000.0,
            z: 1_000.0,
        };
        let expected = |text| starting_hostiles(text, |ally| ally == 1, origin, size);
        assert_eq!(expected(script), [Point { x: 200.0, z: 400.0 }]);
        let alternate = script.replace("StartPosType=3", "StartPosType=2");
        assert!(expected(&alternate)[0].distance(Point { x: 600.0, z: 400.0 }) < 0.1);
    }

    #[test]
    fn occupancy_matches_a_full_scan_including_same_x_and_radius_boundaries() {
        let spots = [
            (0.0, 1.0),
            (0.0, 31.0),
            (0.0, 32.0),
            (5.0, 32.0),
            (100.0, 0.0),
            (129.0, 0.0),
        ]
        .map(|(x, z)| Deposit {
            point: Point { x, z },
            income: 1.0,
        });
        let extractors = [Point { x: 0.0, z: 0.0 }, Point { x: 128.0, z: 0.0 }];
        let full = spots.map(|s| extractors.iter().any(|&e| e.distance(s.point) < 32.0));
        assert_eq!(occupied_deposits(&spots, &extractors, 32.0), full);
        assert_eq!(occupied_deposits(&spots, &[], 32.0), [false; 6]);
    }
}
