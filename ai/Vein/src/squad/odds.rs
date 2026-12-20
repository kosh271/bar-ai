//! Rough answers to two questions: would we win this fight, and could we get
//! away from it?

use super::geometry::distance_to_segment;
use super::{Combatant, RANGE_BUFFER};
use crate::strategy::Point;

/// Within this distance of either side's weapon range, the two are in contact.
const CONTACT_MARGIN: f32 = 64.0;
/// Escape is likely if it costs at most this share of the squad's hit points.
const ESCAPE_LOSS_LIMIT: f32 = 0.25;
/// An enemy this fast relative to us keeps up with a retreat.
const PURSUIT_SPEED_RATIO: f32 = 0.95;
/// Such an enemy is a pursuer only if it can bring a member into range after
/// this many seconds of driving.
const PURSUIT_LEAD: f32 = 3.0;
/// How far beyond its weapon range a mobile enemy still bears on a squad's
/// route, since it can close that distance while the squad passes.
const MOBILE_MARGIN: f32 = 300.0;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Strength {
    pub dps: f32,
    pub health: f32,
}

impl Strength {
    pub fn of<'a>(units: impl IntoIterator<Item = &'a Combatant>) -> Self {
        units.into_iter().fold(Self::default(), |sum, unit| Self {
            dps: sum.dps + unit.dps,
            health: sum.health + unit.health,
        })
    }

    /// Lanchester's square law: a force's fighting power grows with both its
    /// firepower and how long it survives, so concentration pays twice.
    pub fn power(self) -> f32 {
        self.dps * self.health
    }
}

/// How many times stronger the enemy is than us. Above one favours them.
pub fn ratio(ours: Strength, theirs: Strength) -> f32 {
    if theirs.power() <= 0.0 {
        0.0
    } else if ours.power() <= 0.0 {
        f32::INFINITY
    } else {
        theirs.power() / ours.power()
    }
}

/// The enemies that bear on this fight: those in contact with a member, and
/// those that can reach, or nearly reach, a member, the goal or the way there.
pub fn relevant_threats<'a>(
    members: &[Combatant],
    goal: Option<Point>,
    enemies: &'a [Combatant],
) -> Vec<&'a Combatant> {
    let route = super::center(members).zip(goal);
    enemies
        .iter()
        .filter(|enemy| {
            let margin = if enemy.speed > 0.0 {
                MOBILE_MARGIN
            } else {
                RANGE_BUFFER
            };
            let reach = enemy.range + margin;
            in_contact(members, &[enemy])
                || members
                    .iter()
                    .any(|m| enemy.point.distance(m.point) <= reach)
                || route
                    .is_some_and(|(from, to)| distance_to_segment(enemy.point, from, to) <= reach)
        })
        .collect()
}

/// Whether either side is within, or nearly within, weapon range of the other.
pub fn in_contact(members: &[Combatant], threats: &[&Combatant]) -> bool {
    members.iter().any(|member| {
        threats.iter().any(|enemy| {
            let ours = if enemy.targetable { member.range } else { 0.0 };
            member.point.distance(enemy.point) <= enemy.range.max(ours) + CONTACT_MARGIN
        })
    })
}

/// Would leaving work? It fails against nearby pursuers about as fast as we are.
/// Otherwise add up the damage taken while climbing out of each enemy's
/// range, and compare it with the squad's remaining hit points.
pub fn escape_likely(members: &[Combatant], speed: f32, threats: &[&Combatant]) -> bool {
    if speed <= 0.0 || members.is_empty() {
        return false;
    }
    let pursued = threats.iter().any(|enemy| {
        let lunge = enemy.range + enemy.speed * PURSUIT_LEAD;
        enemy.speed >= PURSUIT_SPEED_RATIO * speed
            && members
                .iter()
                .any(|m| m.point.distance(enemy.point) <= lunge)
    });
    if pursued {
        return false;
    }
    let damage: f32 = threats
        .iter()
        .map(|enemy| {
            let depth = members
                .iter()
                .map(|m| enemy.range + RANGE_BUFFER - m.point.distance(enemy.point))
                .fold(0.0, f32::max);
            // A fast enemy too far off to be a pursuer costs little here.
            enemy.dps * depth / (speed - enemy.speed).max(0.25 * speed)
        })
        .sum();
    damage <= ESCAPE_LOSS_LIMIT * Strength::of(members).health
}

#[cfg(test)]
mod tests {
    use super::*;

    fn unit(x: f32, range: f32, speed: f32) -> Combatant {
        Combatant {
            id: 1,
            point: Point { x, z: 0.0 },
            range,
            dps: 50.0,
            laser_dps: 0.0,
            visible: true,
            speed,
            health: 300.0,
            targetable: true,
        }
    }

    #[test]
    fn numbers_count_twice_under_the_square_law() {
        let squad = [unit(0.0, 300.0, 60.0); 4];
        let ratio = ratio(Strength::of(&squad), Strength::of(&squad[..2]));
        assert_eq!(ratio, 0.25);
    }

    #[test]
    fn escape_depends_on_pursuit_speed_and_depth_inside_range() {
        let squad = [unit(0.0, 250.0, 60.0); 2];
        let chaser = unit(200.0, 300.0, 59.0);
        assert!(!escape_likely(&squad, 60.0, &[&chaser]));
        let turret_edge = unit(300.0, 300.0, 0.0);
        assert!(escape_likely(&squad, 60.0, &[&turret_edge]));
        let distant_scout = unit(1_300.0, 200.0, 120.0);
        assert!(escape_likely(&squad, 60.0, &[&distant_scout]));
        let long_gun_close = unit(100.0, 900.0, 0.0);
        assert!(!escape_likely(&squad, 60.0, &[&long_gun_close]));
    }

    #[test]
    fn distant_turrets_are_ignored_and_either_range_makes_contact() {
        let squad = [unit(0.0, 400.0, 60.0)];
        let enemies = [unit(1_000.0, 300.0, 0.0), unit(380.0, 100.0, 40.0)];
        let threats = relevant_threats(&squad, None, &enemies);
        assert_eq!(threats.len(), 1);
        assert!(in_contact(&squad, &threats));
        let goal = Some(Point { x: 900.0, z: 0.0 });
        assert_eq!(relevant_threats(&squad, goal, &enemies).len(), 2);
    }
}
