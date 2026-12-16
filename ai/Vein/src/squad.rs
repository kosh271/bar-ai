//! Movement and close combat policy for a squad with a shared objective.

use crate::strategy::Point;

const FORMATION_SPACING: f32 = 72.0;
const FORMATION_ADVANCE: f32 = 192.0;
const RANGE_BUFFER: f32 = 28.0;
const AIM_BUFFER: f32 = 12.0;
const ZIGZAG_FRAMES: i32 = 30;

#[derive(Clone, Copy, Debug)]
pub struct Combatant {
    pub id: i32,
    pub point: Point,
    pub range: f32,
    pub dps: f32,
    pub laser_dps: f32,
    pub visible: bool,
}

#[derive(Clone, Copy, Debug)]
pub struct Raid {
    pub point: Point,
    pub target: Option<i32>,
    pub specific: bool,
    pub approach_from: Point,
    pub waypoint: Option<Point>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SquadMode {
    Pincer,
    Kite,
    March,
    Idle,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Order {
    Move { unit: i32, point: Point },
    Fight { unit: i32, point: Point },
    Attack { unit: i32, target: i32 },
}

pub fn center(units: &[Combatant]) -> Option<Point> {
    (!units.is_empty()).then(|| Point {
        x: units.iter().map(|unit| unit.point.x).sum::<f32>() / units.len() as f32,
        z: units.iter().map(|unit| unit.point.z).sum::<f32>() / units.len() as f32,
    })
}

pub fn raid_distance(range: f32) -> f32 {
    (range + FORMATION_ADVANCE).clamp(320.0, 900.0)
}

/// Dispatch in priority order. A specific nearby raid can commit to its
/// objective. While scouting or travelling, each member keeps its distance
/// from threats. A quiet transit uses formation slots around the route.
#[cfg_attr(not(test), allow(dead_code))]
pub fn orders(
    units: &[Combatant],
    enemies: &[Combatant],
    raid: Option<Raid>,
    map_size: Point,
    frame: i32,
    passable: impl Fn(&Combatant, Point) -> bool,
) -> Vec<Order> {
    orders_with_mode(units, enemies, raid, map_size, frame, passable).0
}

/// Same as [`orders`], also returning the active squad behavior mode for telemetry.
pub fn orders_with_mode(
    units: &[Combatant],
    enemies: &[Combatant],
    raid: Option<Raid>,
    map_size: Point,
    frame: i32,
    passable: impl Fn(&Combatant, Point) -> bool,
) -> (Vec<Order>, SquadMode) {
    let Some(origin) = center(units) else {
        return (Vec::new(), SquadMode::Idle);
    };
    let path = Waypoints {
        map_size,
        passable: &passable,
    };
    let max_range = units.iter().map(|unit| unit.range).fold(0.0, f32::max);
    let fight_distance = raid_distance(max_range);
    if let Some(raid) =
        raid.filter(|raid| raid.specific && origin.distance(raid.point) <= fight_distance)
    {
        return (pincer(units, origin, raid, &path), SquadMode::Pincer);
    }

    // A safe firing band can be empty, for example against a longer-range
    // turret. Keep moving around the contact toward the shared waypoint.
    let goal = raid.map(|raid| raid.waypoint.unwrap_or(raid.point));
    let retreats: Vec<_> = units
        .iter()
        .map(|unit| kite(unit, enemies, goal, frame, &path))
        .collect();
    if retreats.iter().any(Option::is_some) {
        let out = units
            .iter()
            .zip(retreats)
            .map(|(unit, order)| order.unwrap_or_else(|| move_to(unit, unit.point)))
            .collect();
        return (out, SquadMode::Kite);
    }

    match raid {
        Some(raid) => (
            march(units, origin, raid.waypoint.unwrap_or(raid.point), &path),
            SquadMode::March,
        ),
        None => (Vec::new(), SquadMode::Idle),
    }
}

struct Waypoints<'a> {
    map_size: Point,
    passable: &'a dyn Fn(&Combatant, Point) -> bool,
}

impl Waypoints<'_> {
    fn open(&self, unit: &Combatant, point: Point) -> bool {
        point.on_map(self.map_size) && (self.passable)(unit, point)
    }

    fn inside(&self, point: Point) -> Point {
        Point {
            x: point.x.clamp(0.0, (self.map_size.x - 1.0).max(0.0)),
            z: point.z.clamp(0.0, (self.map_size.z - 1.0).max(0.0)),
        }
    }

    fn clear_segment(&self, unit: &Combatant, goal: Point) -> bool {
        if !self.open(unit, goal) {
            return false;
        }
        let span = unit.point.distance(goal);
        let samples = (span / 48.0).ceil() as usize;
        let heading = direction(unit.point, goal);
        (1..samples).all(|sample| {
            self.open(
                unit,
                offset(unit.point, heading, span * sample as f32 / samples as f32),
            )
        })
    }
}

fn direction(from: Point, to: Point) -> Point {
    let distance = from.distance(to);
    if distance < 0.01 {
        Point { x: 1.0, z: 0.0 }
    } else {
        Point {
            x: (to.x - from.x) / distance,
            z: (to.z - from.z) / distance,
        }
    }
}

fn perpendicular(dir: Point) -> Point {
    Point {
        x: -dir.z,
        z: dir.x,
    }
}

fn offset(point: Point, dir: Point, step: f32) -> Point {
    Point {
        x: point.x + dir.x * step,
        z: point.z + dir.z * step,
    }
}

fn projection(origin: Point, point: Point, axis: Point) -> f32 {
    (point.x - origin.x) * axis.x + (point.z - origin.z) * axis.z
}

fn move_to(unit: &Combatant, point: Point) -> Order {
    Order::Move {
        unit: unit.id,
        point,
    }
}

fn march(units: &[Combatant], origin: Point, goal: Point, path: &Waypoints<'_>) -> Vec<Order> {
    if units.len() == 1 {
        return travel_goal(&units[0], goal, direction(origin, goal), path)
            .map(|point| move_to(&units[0], point))
            .into_iter()
            .collect();
    }

    let forward = direction(origin, goal);
    let lateral = perpendicular(forward);
    let mut members: Vec<_> = units.iter().collect();
    let depth = |unit: &Combatant| projection(origin, unit.point, forward);
    members.sort_by(|a, b| depth(b).total_cmp(&depth(a)).then(a.id.cmp(&b.id)));
    let columns = if members.len() <= 4 {
        members.len()
    } else {
        (members.len() as f32).sqrt().ceil() as usize
    };
    let rows = members.len().div_ceil(columns);
    let half_depth = (rows - 1) as f32 * FORMATION_SPACING * 0.5;
    let spread = depth(members[0]) - depth(members[members.len() - 1]);
    let rear_gap = spread - 2.0 * half_depth;
    // Let a nearby rear row catch up. Once it is too far away to hold for,
    // the other rows keep going and it heads for the same moving formation.
    let advance = if (104.0..=424.0).contains(&rear_gap) {
        0.0
    } else {
        FORMATION_ADVANCE
    };
    let front = offset(origin, forward, advance.min(origin.distance(goal)));

    let mut result = Vec::with_capacity(units.len());
    for (row, members) in members.chunks_mut(columns).enumerate() {
        members.sort_by(|a, b| {
            projection(origin, a.point, lateral)
                .total_cmp(&projection(origin, b.point, lateral))
                .then(a.id.cmp(&b.id))
        });
        let row_center = offset(front, forward, half_depth - row as f32 * FORMATION_SPACING);
        let midpoint = (members.len() - 1) as f32 * 0.5;
        for (column, unit) in members.iter().enumerate() {
            let across = (column as f32 - midpoint) * FORMATION_SPACING;
            let waypoint = [1.0, 0.5, 0.0]
                .into_iter()
                .map(|width| path.inside(offset(row_center, lateral, width * across)))
                .find(|&point| path.open(unit, point))
                .or_else(|| {
                    [FORMATION_SPACING, 0.0]
                        .into_iter()
                        .map(|step| path.inside(offset(row_center, forward, -step)))
                        .find(|&point| path.open(unit, point))
                })
                .or_else(|| travel_goal(unit, offset(goal, lateral, across), forward, path));
            if let Some(waypoint) = waypoint {
                result.push(move_to(unit, waypoint));
            }
        }
    }
    result
}

fn travel_goal(
    unit: &Combatant,
    goal: Point,
    forward: Point,
    path: &Waypoints<'_>,
) -> Option<Point> {
    let side = perpendicular(forward);
    [
        goal,
        offset(goal, side, FORMATION_SPACING),
        offset(goal, side, -FORMATION_SPACING),
        offset(goal, forward, -FORMATION_SPACING),
        offset(goal, forward, FORMATION_SPACING),
        offset(goal, forward, -2.0 * FORMATION_SPACING),
    ]
    .into_iter()
    .map(|point| path.inside(point))
    .find(|&point| path.open(unit, point))
}

fn assault_order(unit: &Combatant, raid: Raid) -> Order {
    raid.target.map_or(
        Order::Fight {
            unit: unit.id,
            point: raid.waypoint.unwrap_or(raid.point),
        },
        |target| Order::Attack {
            unit: unit.id,
            target,
        },
    )
}

struct WingMember<'a> {
    unit: &'a Combatant,
    waypoint: Option<Point>,
    ready: bool,
}

/// Open two firing angles. Prefer the near side of the target's range
/// circle, avoiding a long run through the target. The target may move:
/// reaching a useful angle and firing range is enough to start attacking.
fn pincer(units: &[Combatant], origin: Point, raid: Raid, path: &Waypoints<'_>) -> Vec<Order> {
    if units.len() == 1 {
        return vec![assault_order(&units[0], raid)];
    }

    let approach = if raid.approach_from.distance(raid.point) >= 1.0 {
        raid.approach_from
    } else {
        origin
    };
    let forward = direction(approach, raid.point);
    let lateral = perpendicular(forward);
    let mut members: Vec<_> = units.iter().collect();
    members.sort_by(|a, b| {
        projection(raid.point, a.point, lateral)
            .total_cmp(&projection(raid.point, b.point, lateral))
            .then(a.id.cmp(&b.id))
    });

    let mut wings = [Vec::new(), Vec::new()];
    let left = members.len() / 2;
    for (i, unit) in members.into_iter().enumerate() {
        let wing = usize::from(i >= left);
        let side = if wing == 0 { -1.0 } else { 1.0 };
        let radius = (0.88 * unit.range).clamp(64.0, 760.0);
        let rank = wings[wing].len() as f32;
        let waypoint = [-0.60, -0.35, 0.24, 0.64]
            .into_iter()
            .find_map(|forward_fraction| {
                let turn = (forward_fraction + rank * 0.18_f32).clamp(-0.8_f32, 0.8_f32);
                let across = (1.0 - turn * turn).sqrt() * radius * side;
                let waypoint = offset(offset(raid.point, forward, radius * turn), lateral, across);
                path.clear_segment(unit, waypoint).then_some(waypoint)
            });
        let ready = side * projection(raid.point, unit.point, lateral) >= radius * 0.38
            && unit.point.distance(raid.point) <= unit.range - AIM_BUFFER;
        wings[wing].push(WingMember {
            unit,
            waypoint,
            ready,
        });
    }
    let two_sides_open = wings
        .iter()
        .all(|wing| wing.iter().any(|member| member.waypoint.is_some()));
    let two_sides_ready = wings
        .iter()
        .all(|wing| wing.iter().any(|member| member.ready));
    wings
        .into_iter()
        .flatten()
        .map(|member| {
            if let Some(waypoint) = member
                .waypoint
                .filter(|_| two_sides_open && !(two_sides_ready && member.ready))
            {
                move_to(member.unit, waypoint)
            } else {
                assault_order(member.unit, raid)
            }
        })
        .collect()
}

/// Fight from outside the nearest threatening range where possible. If
/// retreat is necessary, choose a clear path that does not increase danger.
fn kite(
    unit: &Combatant,
    enemies: &[Combatant],
    goal: Option<Point>,
    frame: i32,
    path: &Waypoints<'_>,
) -> Option<Order> {
    let threats: Vec<_> = enemies
        .iter()
        .filter(|enemy| {
            enemy.range > 0.0
                && enemy.dps > 0.0
                && unit.point.distance(enemy.point)
                    <= (enemy.range + (unit.range * 0.6).max(112.0)).max(unit.range + RANGE_BUFFER)
        })
        .collect();
    let nearest = threats.iter().min_by(|a, b| {
        (unit.point.distance(a.point) - a.range)
            .total_cmp(&(unit.point.distance(b.point) - b.range))
            .then(a.id.cmp(&b.id))
    })?;

    let safe = nearest.range + RANGE_BUFFER;
    let reach = (unit.range - AIM_BUFFER).max(0.0);
    let distance = unit.point.distance(nearest.point);
    let has_gap = reach > safe;
    if has_gap && distance >= safe && distance <= reach {
        return Some(if nearest.visible {
            Order::Attack {
                unit: unit.id,
                target: nearest.id,
            }
        } else {
            move_to(unit, unit.point)
        });
    }
    let away = direction(nearest.point, unit.point);
    if !has_gap && distance >= safe {
        let point = goal.and_then(|goal| bypass(unit, away, goal, &threats, path));
        return Some(move_to(unit, point.unwrap_or(unit.point)));
    }

    if has_gap && distance > reach {
        let gap = 0.5 * (reach + safe);
        let point = offset(nearest.point, away, gap);
        // The firing position can be threatened by someone other than our target.
        if path.clear_segment(unit, point) && danger(point, &threats) == 0.0 {
            return Some(move_to(unit, point));
        }
    }

    let (dps, laser_dps) = threats.iter().fold((0.0, 0.0), |(dps, lasers), enemy| {
        (
            dps + enemy.dps,
            lasers + enemy.laser_dps.clamp(0.0, enemy.dps),
        )
    });
    let phase = if (frame / ZIGZAG_FRAMES) % 2 == 0 {
        1.0
    } else {
        -1.0
    };
    let weave = if laser_dps < 0.5 * dps { phase } else { 0.0 };
    let ideal = if has_gap {
        0.5 * (safe + reach)
    } else {
        safe + 100.0
    };
    let step = (ideal - distance).clamp(44.0, 224.0);
    let across = perpendicular(away);
    let retreat = offset(unit.point, away, step);
    let current_danger = danger(unit.point, &threats);
    let offsets = if weave == 0.0 {
        [0.0, 0.65, -0.65, 1.0, -1.0]
    } else {
        [0.55 * weave, 0.0, -0.55 * weave, weave, -weave]
    };
    let retreat = offsets
        .into_iter()
        .map(|side| path.inside(offset(retreat, across, side * step)))
        .filter(|&point| point.distance(unit.point) >= 12.0 && path.clear_segment(unit, point))
        .find(|&point| danger(point, &threats) <= current_danger);
    if let Some(point) = retreat {
        return Some(move_to(unit, point));
    }
    // A blocked retreat can still take a shot when the attacker is already in range.
    (nearest.visible && distance <= reach).then_some(Order::Attack {
        unit: unit.id,
        target: nearest.id,
    })
}

/// Try the direct route, then either tangent to the closest threat.
/// A short step along a tangent may initially increase distance to the
/// destination. Prefer the side facing the goal so the next step agrees.
/// Every sampled position must stay outside *all* observed threat ranges.
fn bypass(
    unit: &Combatant,
    away: Point,
    goal: Point,
    threats: &[&Combatant],
    path: &Waypoints<'_>,
) -> Option<Point> {
    let side = perpendicular(away);
    let step = FORMATION_ADVANCE.min(unit.point.distance(goal));
    let preferred = if projection(unit.point, goal, side) >= 0.0 {
        step
    } else {
        -step
    };
    [
        offset(unit.point, direction(unit.point, goal), step),
        offset(unit.point, side, preferred),
        offset(unit.point, side, -preferred),
    ]
    .into_iter()
    .find(|&point| {
        path.clear_segment(unit, point)
            && threats.iter().all(|t| {
                // Closest point on the segment to this threat. Testing just
                // the endpoint could send a scout through the danger circle.
                let axis = direction(unit.point, point);
                let along = projection(unit.point, t.point, axis).clamp(0.0, step);
                offset(unit.point, axis, along).distance(t.point) >= t.range + RANGE_BUFFER
            })
    })
}

fn danger(point: Point, threats: &[&Combatant]) -> f32 {
    threats
        .iter()
        .map(|enemy| {
            let penetration = (enemy.range + RANGE_BUFFER - point.distance(enemy.point)).max(0.0);
            penetration * enemy.dps
        })
        .sum()
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAP: Point = Point {
        x: 4_096.0,
        z: 4_096.0,
    };

    fn point(x: f32, z: f32) -> Point {
        Point { x, z }
    }

    fn unit(id: i32, x: f32, z: f32, range: f32) -> Combatant {
        Combatant {
            id,
            point: point(x, z),
            range,
            dps: 50.0,
            laser_dps: 0.0,
            visible: true,
        }
    }

    fn move_point(order: Order) -> Point {
        match order {
            Order::Move { point, .. } => point,
            _ => panic!("expected a move, got {order:?}"),
        }
    }

    #[test]
    fn distant_squad_moves_in_separate_formation_slots_and_waits_for_a_nearby_straggler() {
        let raid = Raid {
            point: point(2_000.0, 1_000.0),
            target: None,
            specific: false,
            approach_from: point(1_000.0, 1_000.0),
            waypoint: None,
        };
        let even = [
            unit(1, 1_000.0, 960.0, 300.0),
            unit(2, 1_000.0, 1_040.0, 300.0),
        ];
        let order = orders(&even, &[], Some(raid), MAP, 0, |_, _| true);
        assert_eq!(move_point(order[0]), point(1_192.0, 964.0));
        assert_eq!(move_point(order[1]), point(1_192.0, 1_036.0));
        let behind = [even[0], unit(2, 850.0, 1_040.0, 300.0)];
        let order = orders(&behind, &[], Some(raid), MAP, 0, |_, _| true);
        assert!(order.into_iter().all(|order| move_point(order).x < 1_000.0));
    }

    #[test]
    fn a_close_raid_splits_into_two_wings_then_both_attack() {
        let raid = Raid {
            point: point(1_000.0, 1_000.0),
            target: Some(40),
            specific: true,
            approach_from: point(700.0, 1_000.0),
            waypoint: None,
        };
        let start = [unit(1, 710.0, 980.0, 250.0), unit(2, 710.0, 1_020.0, 250.0)];
        let order = orders(&start, &[], Some(raid), MAP, 0, |_, _| true);
        assert!(move_point(order[0]).z < 850.0 && move_point(order[1]).z > 1_150.0);
        let arrived = [
            Combatant {
                point: move_point(order[0]),
                ..start[0]
            },
            Combatant {
                point: move_point(order[1]),
                ..start[1]
            },
        ];
        let order = orders(&arrived, &[], Some(raid), MAP, 0, |_, _| true);
        assert_eq!(
            order,
            [
                Order::Attack {
                    unit: 1,
                    target: 40
                },
                Order::Attack {
                    unit: 2,
                    target: 40
                }
            ]
        );
        let order = orders(&start, &[], Some(raid), MAP, 0, |_, pos| pos.z >= 950.0);
        assert!(
            order
                .iter()
                .all(|order| matches!(order, Order::Attack { target: 40, .. }))
        );
    }

    #[test]
    fn kiting_fires_in_the_safe_range_band_and_weaves_against_cannon_majority() {
        let attacker = unit(1, 1_360.0, 1_000.0, 420.0);
        let cannon = unit(2, 1_000.0, 1_000.0, 300.0);
        let order = orders(&[attacker], &[cannon], None, MAP, 0, |_, _| true);
        assert_eq!(order, [Order::Attack { unit: 1, target: 2 }]);

        let danger = Combatant {
            point: point(1_275.0, 1_000.0),
            ..attacker
        };
        let run = |enemies: &[Combatant], frame| {
            move_point(orders(&[danger], enemies, None, MAP, frame, |_, _| true)[0])
        };
        let laser = Combatant {
            id: 3,
            laser_dps: 50.0,
            dps: 50.0,
            ..cannon
        };
        let light_laser = Combatant {
            dps: 25.0,
            laser_dps: 25.0,
            ..laser
        };
        assert!(run(&[cannon, light_laser], 0).z > 1_000.0);
        assert!(run(&[cannon, light_laser], ZIGZAG_FRAMES).z < 1_000.0);
        assert_eq!(run(&[cannon, laser], 0).z, 1_000.0);
    }

    #[test]
    fn flanking_units_can_fire_without_chasing_two_moving_waypoints() {
        let raid = Raid {
            point: point(1000.0, 1000.0),
            target: Some(40),
            specific: true,
            approach_from: point(600.0, 1000.0),
            waypoint: None,
        };
        let force = [unit(1, 825.0, 900.0, 250.0), unit(2, 825.0, 1100.0, 250.0)];
        let orders = orders(&force, &[], Some(raid), MAP, 0, |_, _| true);
        assert_eq!(
            orders,
            [
                Order::Attack {
                    unit: 1,
                    target: 40
                },
                Order::Attack {
                    unit: 2,
                    target: 40
                },
            ]
        );
    }

    #[test]
    fn a_prospect_without_a_known_target_kites_a_local_contact() {
        let attacker = unit(1, 1_500.0, 1_000.0, 250.0);
        let enemy = unit(2, 1_750.0, 1_000.0, 300.0);
        let raid = Raid {
            point: enemy.point,
            target: None,
            specific: false,
            approach_from: attacker.point,
            waypoint: None,
        };
        let order = orders(&[attacker], &[enemy], Some(raid), MAP, 0, |_, _| true);
        assert!(move_point(order[0]).x < attacker.point.x);
    }

    #[test]
    fn kiting_holds_the_safe_band_when_a_threat_leaves_sight() {
        let attacker = unit(1, 1_360.0, 1_000.0, 420.0);
        let enemy = Combatant {
            visible: false,
            ..unit(2, 1_000.0, 1_000.0, 300.0)
        };
        let order = orders(&[attacker], &[enemy], None, MAP, 0, |_, _| true);
        assert_eq!(move_point(order[0]), attacker.point);
    }

    #[test]
    fn outranged_scout_goes_around_the_defender_without_entering_range() {
        let scout = unit(1, 500.0, 1000.0, 220.0);
        let defender = unit(2, 940.0, 1000.0, 390.0);
        let raid = Raid {
            point: point(1800.0, 1050.0),
            target: None,
            specific: false,
            approach_from: scout.point,
            waypoint: None,
        };
        let open = |_: &Combatant, _: Point| true;
        let turn = move_point(orders(&[scout], &[defender], Some(raid), MAP, 0, open)[0]);
        assert!(turn.z > scout.point.z);
        assert!(turn.distance(defender.point) > defender.range + RANGE_BUFFER);
        let blocked = |_: &Combatant, p: Point| p.z <= scout.point.z;
        let other = move_point(orders(&[scout], &[defender], Some(raid), MAP, 0, blocked)[0]);
        assert!(other.z < scout.point.z);
        let mut traveler = scout;
        for _ in 0..12 {
            let step = orders(&[traveler], &[defender], Some(raid), MAP, 0, open);
            traveler.point = move_point(step[0]);
            assert!(traveler.point.distance(defender.point) >= defender.range + RANGE_BUFFER);
        }
        assert!(traveler.point.distance(raid.point) < 10.0);
    }
}
