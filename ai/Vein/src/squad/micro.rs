//! Stand-off movement for a lone unit: fire from outside the enemy's reach,
//! back away when too close, and go around what it cannot fight.

use super::geometry::{
    Waypoints, direction, distance_to_segment, offset, perpendicular, projection,
};
use super::{AIM_BUFFER, Combatant, FORMATION_ADVANCE, Order, RANGE_BUFFER, move_to};
use crate::strategy::Point;

const ZIGZAG_FRAMES: i32 = 30;

/// Which way to sidestep this moment: -1, 0 or 1. Weaving only spoils the aim
/// of projectiles, so there is none when lasers do most of the damage.
pub(super) fn weave(frame: i32, threats: &[&Combatant]) -> f32 {
    let (dps, laser_dps) = threats.iter().fold((0.0, 0.0), |(dps, lasers), enemy| {
        (
            dps + enemy.dps,
            lasers + enemy.laser_dps.clamp(0.0, enemy.dps),
        )
    });
    if laser_dps >= 0.5 * dps {
        0.0
    } else if (frame / ZIGZAG_FRAMES) % 2 == 0 {
        1.0
    } else {
        -1.0
    }
}

/// Fight from outside the nearest threatening range where possible. If
/// retreat is necessary, choose a clear path that does not increase danger.
pub(super) fn kite(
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

    let weave = weave(frame, &threats);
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
/// The whole segment must stay outside *all* observed threat ranges.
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
                // The whole segment, so that a scout does not cross a danger
                // circle which both endpoints are outside.
                distance_to_segment(t.point, unit.point, point) >= t.range + RANGE_BUFFER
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
