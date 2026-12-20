//! Keep a squad in ranks: marching to a goal, or deployed as a firing line.

use super::geometry::{Waypoints, direction, offset, perpendicular, projection, travel_goal};
use super::micro::weave;
use super::{
    AIM_BUFFER, Combatant, FORMATION_ADVANCE, FORMATION_SPACING, Order, RANGE_BUFFER, move_to,
};
use crate::strategy::Point;

/// Sideways sway of a closing line under cannon fire.
const SWAY: f32 = 48.0;

/// Give each unit a place in ranks of `columns` centred on `center`, facing
/// `forward`. Units keep their relative order, front to back and left to
/// right, so they don't cross each other. A blocked place narrows the rank,
/// then drops back, then falls back to a spot near `fallback`.
fn assign_slots<'a>(
    units: &'a [Combatant],
    center: Point,
    forward: Point,
    columns: usize,
    fallback: Point,
    path: &Waypoints<'_>,
) -> Vec<(&'a Combatant, Point)> {
    let lateral = perpendicular(forward);
    let mut members: Vec<_> = units.iter().collect();
    let depth = |unit: &Combatant| projection(center, unit.point, forward);
    members.sort_by(|a, b| depth(b).total_cmp(&depth(a)).then(a.id.cmp(&b.id)));
    let rows = members.len().div_ceil(columns);
    let half_depth = (rows - 1) as f32 * FORMATION_SPACING * 0.5;

    let mut slots = Vec::with_capacity(units.len());
    for (row, members) in members.chunks_mut(columns).enumerate() {
        members.sort_by(|a, b| {
            projection(center, a.point, lateral)
                .total_cmp(&projection(center, b.point, lateral))
                .then(a.id.cmp(&b.id))
        });
        let row_center = offset(center, forward, half_depth - row as f32 * FORMATION_SPACING);
        let midpoint = (members.len() - 1) as f32 * 0.5;
        for (column, &unit) in members.iter().enumerate() {
            let across = (column as f32 - midpoint) * FORMATION_SPACING;
            let slot = [1.0, 0.5, 0.0]
                .into_iter()
                .map(|width| path.inside(offset(row_center, lateral, width * across)))
                .find(|&point| path.open(unit, point))
                .or_else(|| {
                    [FORMATION_SPACING, 0.0]
                        .into_iter()
                        .map(|step| path.inside(offset(row_center, forward, -step)))
                        .find(|&point| path.open(unit, point))
                })
                .or_else(|| travel_goal(unit, offset(fallback, lateral, across), forward, path));
            if let Some(slot) = slot {
                slots.push((unit, slot));
            }
        }
    }
    slots
}

/// Extra front-to-back stretch, in world units, for which the front ranks wait.
/// Less is tight enough to keep moving; more is too far to hold for.
const REGROUP_GAP: std::ops::RangeInclusive<f32> = 104.0..=424.0;

/// Advance toward `goal` in a compact block, a short step at a time.
pub(super) fn march(
    units: &[Combatant],
    origin: Point,
    goal: Point,
    wait_for_rear: bool,
    path: &Waypoints<'_>,
) -> Vec<Order> {
    let forward = direction(origin, goal);
    if let [unit] = units {
        return travel_goal(unit, goal, forward, path)
            .map(|point| move_to(unit, point))
            .into_iter()
            .collect();
    }
    let columns = if units.len() <= 4 {
        units.len()
    } else {
        (units.len() as f32).sqrt().ceil() as usize
    };
    let rows = units.len().div_ceil(columns);
    let depths = || units.iter().map(|u| projection(origin, u.point, forward));
    let spread =
        depths().fold(f32::NEG_INFINITY, f32::max) - depths().fold(f32::INFINITY, f32::min);
    let rear_gap = spread - (rows - 1) as f32 * FORMATION_SPACING;
    // Let a nearby rear row catch up. Once it is too far away to hold for,
    // the other rows keep going and it heads for the same moving formation.
    let advance = if wait_for_rear && REGROUP_GAP.contains(&rear_gap) {
        0.0
    } else {
        FORMATION_ADVANCE
    };
    let front = offset(origin, forward, advance.min(origin.distance(goal)));
    assign_slots(units, front, forward, columns, goal, path)
        .into_iter()
        .map(|(unit, slot)| move_to(unit, slot))
        .collect()
}

/// Deploy facing the nearest threat we can hurt. If our shortest-ranged member
/// outranges it, stand midway between its reach and ours; otherwise press in.
/// Members with a target in reach concentrate fire, except that those inside an
/// outranged enemy's reach step back to their places instead.
pub(super) fn battle_line(
    units: &[Combatant],
    origin: Point,
    threats: &[&Combatant],
    goal: Option<Point>,
    frame: i32,
    path: &Waypoints<'_>,
) -> Vec<Order> {
    let gap = |enemy: &Combatant| origin.distance(enemy.point) - enemy.range;
    let anchor = threats
        .iter()
        .filter(|enemy| enemy.targetable)
        .min_by(|a, b| gap(a).total_cmp(&gap(b)).then(a.id.cmp(&b.id)));
    let Some(anchor) = anchor else {
        // Nothing to line up against, such as fire from out of sight. Keep
        // pushing toward the objective, shooting at whatever appears.
        let Some(goal) = goal.or_else(|| threats.first().map(|enemy| enemy.point)) else {
            return Vec::new();
        };
        return march(units, origin, goal, true, path)
            .into_iter()
            .map(|order| match order {
                Order::Move { unit, point } => Order::Fight { unit, point },
                other => other,
            })
            .collect();
    };

    let safe = anchor.range + RANGE_BUFFER;
    let shortest = units.iter().map(|u| u.range).fold(f32::INFINITY, f32::min);
    let reach = (shortest - AIM_BUFFER).max(0.0);
    let outranging = reach > safe;
    let standoff = if outranging {
        0.5 * (safe + reach)
    } else {
        0.9 * reach
    };
    let sway = if outranging {
        0.0
    } else {
        SWAY * weave(frame, threats)
    };
    let facing = direction(origin, anchor.point);
    let center = offset(
        offset(anchor.point, facing, -standoff),
        perpendicular(facing),
        sway,
    );
    // At most two ranks, so that nearly everyone can fire.
    let columns = if units.len() <= 5 {
        units.len()
    } else {
        units.len().div_ceil(2)
    };
    assign_slots(units, center, facing, columns, center, path)
        .into_iter()
        .map(|(unit, slot)| {
            let exposed = outranging && unit.point.distance(anchor.point) < anchor.range;
            match focus_target(unit, threats).filter(|_| !exposed) {
                Some(target) => Order::Attack {
                    unit: unit.id,
                    target,
                },
                None if outranging => move_to(unit, slot),
                None => Order::Fight {
                    unit: unit.id,
                    point: slot,
                },
            }
        })
        .collect()
}

/// The weakest visible threat this unit can hit from where it stands. Since
/// squad mates see the same targets, they tend to pick the same one.
fn focus_target(unit: &Combatant, threats: &[&Combatant]) -> Option<i32> {
    threats
        .iter()
        .filter(|enemy| {
            enemy.visible
                && enemy.targetable
                && unit.point.distance(enemy.point) <= unit.range - AIM_BUFFER
        })
        .min_by(|a, b| {
            a.health
                .total_cmp(&b.health)
                .then_with(|| {
                    unit.point
                        .distance(a.point)
                        .total_cmp(&unit.point.distance(b.point))
                })
                .then(a.id.cmp(&b.id))
        })
        .map(|enemy| enemy.id)
}
