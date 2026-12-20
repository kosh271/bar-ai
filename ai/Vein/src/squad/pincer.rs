//! Split a squad into two wings that open fire on a raid target from
//! opposite sides.

use super::geometry::{Waypoints, direction, offset, perpendicular, projection};
use super::{AIM_BUFFER, Combatant, Order, Raid, move_to};
use crate::strategy::Point;

pub(super) fn assault_order(unit: &Combatant, raid: Raid) -> Order {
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

/// Open two firing angles. Prefer the near side of a circle around the target
/// sized to our own range, avoiding a long run through the target. The target may move:
/// reaching a useful angle and firing range is enough to start attacking.
pub(super) fn pincer(
    units: &[Combatant],
    origin: Point,
    raid: Raid,
    path: &Waypoints<'_>,
) -> Vec<Order> {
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
