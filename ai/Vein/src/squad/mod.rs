//! How a squad moves and fights as one body.
//!
//! [`posture`] decides whether the squad is advancing, engaged or falling
//! back, using the estimates in [`odds`]. [`orders`] then turns that posture
//! into one order per member:
//!
//! | Posture  | Squad of two or more                | Lone unit              |
//! |----------|-------------------------------------|------------------------|
//! | Advance  | march in formation, pincer a raid   | pincer, kite or march  |
//! | Engage   | fight as a line ([`formation`])     | pincer, kite or march  |
//! | Withdraw | march to the rally point together   | march to the rally     |
//!
//! A grouped unit never flees on its own; at most it steps back to its place in
//! the line. Per-unit stand-off movement
//! ([`micro`]) is for lone scouts and raiders only.

mod formation;
mod geometry;
mod micro;
pub mod odds;
mod pincer;
pub mod posture;
#[cfg(test)]
mod tests;

use crate::strategy::Point;
use geometry::Waypoints;
use posture::Posture;

const FORMATION_SPACING: f32 = 72.0;
const FORMATION_ADVANCE: f32 = 192.0;
/// Stay this far beyond an enemy's weapon range to be out of its reach.
pub const RANGE_BUFFER: f32 = 28.0;
/// Close this far inside our own range so a shot is not lost to small moves.
const AIM_BUFFER: f32 = 12.0;

/// One unit as the tactical planner sees it, friend or foe.
#[derive(Clone, Copy, Debug)]
pub struct Combatant {
    pub id: i32,
    pub point: Point,
    pub range: f32,
    pub dps: f32,
    pub laser_dps: f32,
    pub visible: bool,
    /// World units per second. Zero for a turret.
    pub speed: f32,
    /// Current hit points, or those last seen.
    pub health: f32,
    /// Whether the squad's weapons can damage it. Always true for members.
    pub targetable: bool,
}

/// The squad's current objective.
#[derive(Clone, Copy, Debug)]
pub struct Raid {
    pub point: Point,
    /// The enemy unit, only while it is visible.
    pub target: Option<i32>,
    /// A known unit we can damage, not just a place.
    pub specific: bool,
    /// Where the run began, which sets the pincer's axis.
    pub approach_from: Point,
    /// An intermediate point to head for first.
    pub waypoint: Option<Point>,
}

/// The squad-level decision that shapes this update's orders.
#[derive(Clone, Copy, Debug)]
pub struct Intent {
    pub posture: Posture,
    /// Where a withdrawing squad is heading.
    pub rally: Point,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SquadMode {
    Pincer,
    Kite,
    March,
    Line,
    Withdraw,
    Idle,
}

impl SquadMode {
    /// How the trace names orders issued in this mode.
    pub fn order_label(self) -> &'static str {
        match self {
            Self::Pincer => "SquadPincer",
            Self::Kite => "SquadKite",
            Self::March => "SquadMarch",
            Self::Line => "SquadLine",
            Self::Withdraw => "SquadWithdraw",
            Self::Idle => "SquadIdle",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Order {
    Move { unit: i32, point: Point },
    Fight { unit: i32, point: Point },
    Attack { unit: i32, target: i32 },
}

pub fn center<'a>(units: impl IntoIterator<Item = &'a Combatant>) -> Option<Point> {
    let (mut x, mut z, mut count) = (0.0, 0.0, 0);
    for unit in units {
        x += unit.point.x;
        z += unit.point.z;
        count += 1;
    }
    (count > 0).then(|| Point {
        x: x / count as f32,
        z: z / count as f32,
    })
}

pub fn raid_distance(range: f32) -> f32 {
    (range + FORMATION_ADVANCE).clamp(320.0, 900.0)
}

fn move_to(unit: &Combatant, point: Point) -> Order {
    Order::Move {
        unit: unit.id,
        point,
    }
}

/// Turn the squad's intent into member orders, and name the movement pattern
/// used for telemetry. `passable` says whether a member can stand at a point.
pub fn orders(
    units: &[Combatant],
    enemies: &[Combatant],
    raid: Option<Raid>,
    intent: Intent,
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
    if intent.posture == Posture::Withdraw {
        // Falling back does not wait for stragglers.
        let orders = formation::march(units, origin, intent.rally, false, &path);
        return (orders, SquadMode::Withdraw);
    }
    if let [unit] = units {
        return lone_orders(unit, enemies, raid, frame, &path);
    }
    if intent.posture == Posture::Engage {
        let threats: Vec<_> = enemies.iter().collect();
        let goal = raid.map(|raid| raid.waypoint.unwrap_or(raid.point));
        let orders = formation::battle_line(units, origin, &threats, goal, frame, &path);
        return (orders, SquadMode::Line);
    }
    let max_range = units.iter().map(|unit| unit.range).fold(0.0, f32::max);
    match raid {
        Some(raid) if raid.specific && origin.distance(raid.point) <= raid_distance(max_range) => {
            let orders = pincer::pincer(units, origin, raid, &path);
            (orders, SquadMode::Pincer)
        }
        Some(raid) => {
            let goal = raid.waypoint.unwrap_or(raid.point);
            let orders = formation::march(units, origin, goal, true, &path);
            (orders, SquadMode::March)
        }
        None => (Vec::new(), SquadMode::Idle),
    }
}

/// A scout or lone raider commits to a nearby specific target. Otherwise it
/// keeps its distance from threats on the way to its goal.
fn lone_orders(
    unit: &Combatant,
    enemies: &[Combatant],
    raid: Option<Raid>,
    frame: i32,
    path: &Waypoints<'_>,
) -> (Vec<Order>, SquadMode) {
    if let Some(raid) =
        raid.filter(|r| r.specific && unit.point.distance(r.point) <= raid_distance(unit.range))
    {
        return (vec![pincer::assault_order(unit, raid)], SquadMode::Pincer);
    }
    let goal = raid.map(|raid| raid.waypoint.unwrap_or(raid.point));
    if let Some(order) = micro::kite(unit, enemies, goal, frame, path) {
        return (vec![order], SquadMode::Kite);
    }
    match goal {
        Some(goal) => (
            formation::march(std::slice::from_ref(unit), unit.point, goal, true, path),
            SquadMode::March,
        ),
        None => (Vec::new(), SquadMode::Idle),
    }
}
