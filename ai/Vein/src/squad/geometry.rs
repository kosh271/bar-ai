//! Vector helpers and the passability-aware waypoint checks shared by every
//! movement pattern.

use super::{Combatant, FORMATION_SPACING};
use crate::strategy::Point;

pub(super) struct Waypoints<'a> {
    pub(super) map_size: Point,
    pub(super) passable: &'a dyn Fn(&Combatant, Point) -> bool,
}

impl Waypoints<'_> {
    pub(super) fn open(&self, unit: &Combatant, point: Point) -> bool {
        point.on_map(self.map_size) && (self.passable)(unit, point)
    }

    pub(super) fn inside(&self, point: Point) -> Point {
        Point {
            x: point.x.clamp(0.0, (self.map_size.x - 1.0).max(0.0)),
            z: point.z.clamp(0.0, (self.map_size.z - 1.0).max(0.0)),
        }
    }

    pub(super) fn clear_segment(&self, unit: &Combatant, goal: Point) -> bool {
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

pub(super) fn direction(from: Point, to: Point) -> Point {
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

pub(super) fn perpendicular(dir: Point) -> Point {
    Point {
        x: -dir.z,
        z: dir.x,
    }
}

pub(super) fn offset(point: Point, dir: Point, step: f32) -> Point {
    Point {
        x: point.x + dir.x * step,
        z: point.z + dir.z * step,
    }
}

pub(super) fn projection(origin: Point, point: Point, axis: Point) -> f32 {
    (point.x - origin.x) * axis.x + (point.z - origin.z) * axis.z
}

pub(super) fn distance_to_segment(point: Point, from: Point, to: Point) -> f32 {
    let axis = direction(from, to);
    let along = projection(from, point, axis).clamp(0.0, from.distance(to));
    offset(from, axis, along).distance(point)
}

/// The goal itself, or the closest open spot just beside, short of or past it.
pub(super) fn travel_goal(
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
