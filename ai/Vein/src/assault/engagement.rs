//! What one squad remembers between updates to decide its posture: how long
//! it has held it, when it was last hurt and which fight it turned down.

use super::CONTACT_RANGE;
use crate::hysteresis::{Change, Held};
use crate::squad::odds::{self, Strength};
use crate::squad::posture::{self, Posture, Proposal, Situation};
use crate::squad::{self, Combatant};
use crate::strategy::Point;

/// Losing hit points this recently counts as being under fire.
const UNDER_FIRE_FRAMES: i32 = 60;
/// Friendly units this close to our squad, or within `CONTACT_RANGE` of the
/// enemy's centre, count on our side.
const SUPPORT_RADIUS: f32 = 800.0;
/// How far a withdrawing squad will look for friends to fall back on.
const REGROUP_RADIUS: f32 = 2_000.0;
const AT_RALLY: f32 = 300.0;
/// The enemy we last withdrew from is remembered for this long (frames) and
/// this far, because sightings fade within seconds and the squad would otherwise
/// walk back into it. Engaging clears the memory.
const DECLINE_MEMORY: i32 = 30 * 30;
pub(super) const DECLINE_RADIUS: f32 = 900.0;

#[derive(Clone, Copy)]
struct Declined {
    point: Point,
    theirs: Strength,
    until: i32,
}

pub(super) struct Inputs<'a> {
    pub members: &'a [Combatant],
    pub enemies: &'a [Combatant],
    /// Members of other squads that are not withdrawing.
    pub friends: &'a [Combatant],
    pub goal: Option<Point>,
    pub rally: Point,
    pub frame: i32,
}

/// The outcome of one update, including the estimates behind it for the log.
pub(super) struct Assessment {
    pub change: Change,
    pub reason: &'static str,
    pub ratio: f32,
    pub escape: bool,
}

pub(super) struct Engagement {
    posture: Held<Posture>,
    health: Vec<(i32, f32)>,
    hit_at: Option<i32>,
    declined: Option<Declined>,
}

impl Engagement {
    pub fn new(frame: i32) -> Self {
        Self {
            posture: Held::new(Posture::Advance, frame),
            health: Vec::new(),
            hit_at: None,
            declined: None,
        }
    }

    pub fn posture(&self) -> Posture {
        self.posture.get()
    }

    /// Where the fight this squad turned down was, while it still remembers.
    pub fn declined_point(&self, frame: i32) -> Option<Point> {
        self.declined
            .filter(|declined| frame < declined.until)
            .map(|declined| declined.point)
    }

    pub fn update(&mut self, input: &Inputs<'_>) -> Assessment {
        let Inputs {
            members,
            enemies,
            friends,
            goal,
            rally,
            frame,
        } = *input;
        if took_damage(&self.health, members) {
            self.hit_at = Some(frame);
        }
        self.health = members.iter().map(|m| (m.id, m.health)).collect();

        let origin = squad::center(members).unwrap_or(rally);
        let threats = odds::relevant_threats(members, goal, enemies);
        let threat_center = squad::center(threats.iter().copied());
        // Judge the whole local battle, not just our own squad. A reinforcement
        // then holds back unless the combined force is not badly outmatched.
        let support = friends.iter().filter(|friend| {
            origin.distance(friend.point) <= SUPPORT_RADIUS
                || threat_center.is_some_and(|at| at.distance(friend.point) <= CONTACT_RANGE)
        });
        let ours = Strength::of(members.iter().chain(support));
        let mut theirs = Strength::of(threats.iter().copied());
        if let Some(declined) = self.declined.filter(|d| frame < d.until) {
            let near = |p: Point| p.distance(declined.point) <= DECLINE_RADIUS;
            if (near(origin) || goal.is_some_and(near)) && declined.theirs.power() > theirs.power()
            {
                theirs = declined.theirs;
            }
        }

        let speed = members
            .iter()
            .map(|m| m.speed)
            .fold(f32::INFINITY, f32::min);
        let situation = Situation {
            odds_ratio: odds::ratio(ours, theirs),
            contact: odds::in_contact(members, &threats),
            under_fire: self
                .hit_at
                .is_some_and(|hit| frame - hit <= UNDER_FIRE_FRAMES),
            escape: odds::escape_likely(members, speed, &threats),
            at_rally: origin.distance(rally) <= AT_RALLY,
        };
        let current = self.posture.get();
        // A lone unit looks after itself by keeping its distance on the way.
        // Declining fights on its behalf would stop it scouting.
        let Proposal {
            posture,
            urgent,
            reason,
        } = if members.len() == 1 {
            Proposal {
                posture: Posture::Advance,
                urgent: true,
                reason: "lone unit",
            }
        } else {
            posture::propose(current, &situation)
        };
        let change = self
            .posture
            .propose(posture::hold(current), frame, posture, urgent);
        if change.switched() {
            match posture {
                Posture::Withdraw => {
                    self.declined = threat_center.map(|point| Declined {
                        point,
                        theirs,
                        until: frame + DECLINE_MEMORY,
                    });
                }
                Posture::Engage => self.declined = None,
                Posture::Advance => (),
            }
        }
        Assessment {
            change,
            reason,
            ratio: situation.odds_ratio,
            escape: situation.escape,
        }
    }
}

/// A member lost hit points, or is gone, since the previous update.
fn took_damage(previous: &[(i32, f32)], now: &[Combatant]) -> bool {
    previous.iter().any(|&(id, health)| {
        now.iter()
            .find(|unit| unit.id == id)
            .is_none_or(|unit| unit.health < health - 1.0)
    })
}

/// Fall back on the nearest friendly squad that lies away from the threat.
/// Without one, go home.
pub(super) fn rally_point(
    origin: Point,
    threats: &[Combatant],
    anchors: &[Point],
    home: Point,
) -> Point {
    let Some(threat) = threats
        .iter()
        .min_by(|a, b| {
            origin
                .distance(a.point)
                .total_cmp(&origin.distance(b.point))
        })
        .map(|threat| threat.point)
    else {
        return home;
    };
    anchors
        .iter()
        .copied()
        .filter(|&anchor| {
            origin.distance(anchor) <= REGROUP_RADIUS
                && threat.distance(anchor) > threat.distance(origin)
        })
        .min_by(|a, b| origin.distance(*a).total_cmp(&origin.distance(*b)))
        .unwrap_or(home)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn unit(id: i32, x: f32, speed: f32) -> Combatant {
        Combatant {
            id,
            point: Point { x, z: 0.0 },
            range: 300.0,
            dps: 50.0,
            laser_dps: 0.0,
            visible: true,
            speed,
            health: 300.0,
            targetable: true,
        }
    }

    const HOME: Point = Point {
        x: -3_000.0,
        z: 0.0,
    };

    fn update(
        engagement: &mut Engagement,
        members: &[Combatant],
        enemies: &[Combatant],
        friends: &[Combatant],
        frame: i32,
    ) -> Posture {
        engagement.update(&Inputs {
            members,
            enemies,
            friends,
            goal: None,
            rally: HOME,
            frame,
        });
        engagement.posture()
    }

    #[test]
    fn a_declined_army_is_remembered_after_it_leaves_sight() {
        let squad = [unit(1, 0.0, 60.0), unit(2, 0.0, 60.0)];
        let army: Vec<_> = (10..16).map(|id| unit(id, 550.0, 40.0)).collect();
        let mut engagement = Engagement::new(0);
        assert_eq!(
            update(&mut engagement, &squad, &army, &[], 0),
            Posture::Withdraw
        );
        assert!(engagement.declined_point(400).is_some());
        assert_eq!(
            update(&mut engagement, &squad, &[], &[], 400),
            Posture::Withdraw
        );
        assert_eq!(
            update(&mut engagement, &squad, &[], &[], DECLINE_MEMORY),
            Posture::Advance
        );
    }

    #[test]
    fn nearby_friends_turn_a_lost_fight_into_a_good_one() {
        let squad = [unit(1, 0.0, 60.0), unit(2, 0.0, 60.0)];
        let enemies: Vec<_> = (10..14).map(|id| unit(id, 550.0, 40.0)).collect();
        let friends = [unit(3, -100.0, 60.0), unit(4, -150.0, 60.0)];
        let mut alone = Engagement::new(0);
        assert_eq!(
            update(&mut alone, &squad, &enemies, &[], 0),
            Posture::Withdraw
        );
        let mut supported = Engagement::new(0);
        assert_eq!(
            update(&mut supported, &squad, &enemies, &friends, 0),
            Posture::Advance
        );
    }

    #[test]
    fn a_lone_scout_does_not_decline_fights() {
        let scout = [unit(1, 0.0, 60.0)];
        let army: Vec<_> = (10..16).map(|id| unit(id, 550.0, 40.0)).collect();
        let mut engagement = Engagement::new(0);
        assert_eq!(
            update(&mut engagement, &scout, &army, &[], 0),
            Posture::Advance
        );
    }

    #[test]
    fn losing_hit_points_or_a_member_means_under_fire() {
        let before = [(1, 300.0), (2, 300.0)];
        let both = [unit(1, 0.0, 60.0), unit(2, 0.0, 60.0)];
        assert!(!took_damage(&before, &both));
        assert!(took_damage(&before, &both[..1]));
        let hurt = [
            both[0],
            Combatant {
                health: 200.0,
                ..both[1]
            },
        ];
        assert!(took_damage(&before, &hurt));
    }

    #[test]
    fn rally_prefers_friends_behind_us_over_home() {
        let origin = Point { x: 0.0, z: 0.0 };
        let enemy = [unit(10, 500.0, 40.0)];
        let ahead = Point { x: 400.0, z: 0.0 };
        let behind = Point { x: -600.0, z: 0.0 };
        assert_eq!(rally_point(origin, &enemy, &[ahead, behind], HOME), behind);
        assert_eq!(rally_point(origin, &enemy, &[ahead], HOME), HOME);
    }
}
