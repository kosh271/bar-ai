//! Whether a squad is advancing, fighting or falling back.
//!
//! Before contact an overwhelming enemy is declined. Once fighting, losses
//! alone never send a squad running: it leaves only when the odds are bad
//! *and* it would probably get away. [`crate::hysteresis`] keeps a posture
//! from changing back too soon.

use crate::hysteresis::Hold;

/// Before contact, turn down a fight at or above this enemy-to-us ratio. By
/// the square law, two means about 40% more units than we have.
const DECLINE_RATIO: f32 = 2.0;
/// Advance again only at parity or better.
const ADVANCE_RATIO: f32 = 1.0;
/// Once engaged, consider leaving only when clearly losing.
const RETREAT_RATIO: f32 = 3.0;
/// Once engaged, leave at once if the fight is this hopeless and escape works.
const HOPELESS_RATIO: f32 = 6.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Posture {
    Advance,
    Engage,
    Withdraw,
}

#[derive(Clone, Copy)]
pub struct Situation {
    /// Enemy strength over ours, from [`super::odds::ratio`].
    pub odds_ratio: f32,
    pub contact: bool,
    pub under_fire: bool,
    pub escape: bool,
    /// Already at the fallback point, so there is nowhere left to go.
    pub at_rally: bool,
}

pub struct Proposal {
    pub posture: Posture,
    /// Too pressing to wait out the current posture's hold.
    pub urgent: bool,
    pub reason: &'static str,
}

/// The posture this situation calls for. Rules are checked in order.
pub fn propose(current: Posture, s: &Situation) -> Proposal {
    use Posture::{Advance, Engage, Withdraw};
    let fighting = s.contact || s.under_fire;
    let can_leave = s.escape && !s.at_rally;
    let (posture, urgent, reason) = match current {
        Advance if fighting && s.odds_ratio >= DECLINE_RATIO && can_leave => {
            (Withdraw, true, "outmatched at first contact")
        }
        Advance if fighting => (Engage, true, "contact"),
        Advance if s.odds_ratio >= DECLINE_RATIO && !s.at_rally => {
            (Withdraw, true, "declined an overwhelming fight")
        }
        Engage if fighting && s.odds_ratio >= HOPELESS_RATIO && can_leave => {
            (Withdraw, true, "hopeless and able to escape")
        }
        Engage if fighting && s.odds_ratio >= RETREAT_RATIO && can_leave => {
            (Withdraw, false, "losing and able to escape")
        }
        Engage if !fighting => (Advance, false, "contact ended"),
        Withdraw if fighting && !can_leave => (Engage, true, "caught, so turn and fight"),
        Withdraw if !fighting && s.odds_ratio <= ADVANCE_RATIO => (Advance, false, "odds restored"),
        _ => (current, false, "unchanged"),
    };
    Proposal {
        posture,
        urgent,
        reason,
    }
}

/// How long a posture lasts before a non-urgent change.
pub fn hold(current: Posture) -> Hold {
    let min_frames = match current {
        // Every change out of Advance is urgent, so it needs no hold.
        Posture::Advance => 0,
        Posture::Engage => 240,
        Posture::Withdraw => 300,
    };
    Hold {
        min_frames,
        margin: 0.0,
    }
}

#[cfg(test)]
mod tests {
    use super::Posture::{Advance, Engage, Withdraw};
    use super::*;

    const CALM: Situation = Situation {
        odds_ratio: 0.0,
        contact: false,
        under_fire: false,
        escape: true,
        at_rally: false,
    };

    fn next(current: Posture, s: Situation) -> Posture {
        propose(current, &s).posture
    }

    #[test]
    fn an_overwhelming_fight_is_declined_before_contact() {
        let big = Situation {
            odds_ratio: 2.0,
            ..CALM
        };
        assert_eq!(next(Advance, big), Withdraw);
        let home = Situation {
            at_rally: true,
            ..big
        };
        assert_eq!(next(Advance, home), Advance);
    }

    #[test]
    fn an_engaged_squad_leaves_only_if_losing_and_able_to() {
        let losing = Situation {
            odds_ratio: 4.0,
            contact: true,
            ..CALM
        };
        let caught = Situation {
            escape: false,
            ..losing
        };
        assert_eq!(next(Engage, caught), Engage);
        let retreat = propose(Engage, &losing);
        assert_eq!((retreat.posture, retreat.urgent), (Withdraw, false));
        assert_eq!(next(Withdraw, caught), Engage);
    }

    #[test]
    fn close_odds_keep_the_current_posture() {
        let even = Situation {
            odds_ratio: 1.5,
            ..CALM
        };
        assert_eq!(next(Advance, even), Advance);
        assert_eq!(next(Withdraw, even), Withdraw);
    }
}
