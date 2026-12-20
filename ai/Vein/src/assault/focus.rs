//! Which enemy an interception is chasing. Taking the nearest contact afresh
//! each update makes a squad swing between targets that are about as close.

use crate::hysteresis::{Held, Hold, choose};
use crate::native::UnitId;

/// Within a priority tier, a new contact takes over only after 120 frames (4 s)
/// and only if it is more than 40% closer.
const FOCUS_HOLD: Hold = Hold {
    min_frames: 120,
    margin: 0.4,
};

#[derive(Clone, Copy, Debug)]
pub(super) struct Focus {
    pub unit: UnitId,
    /// Higher tiers take over at once.
    pub tier: u8,
    pub distance: f32,
}

/// Pick this update's target from the contacts that still qualify. A held
/// target that is no longer among them is dropped immediately.
pub(super) fn retarget(
    slot: &mut Option<Held<UnitId>>,
    candidates: &[Focus],
    frame: i32,
) -> Option<Focus> {
    let best = candidates.iter().copied().max_by(|a, b| {
        a.tier
            .cmp(&b.tier)
            .then_with(|| b.distance.total_cmp(&a.distance))
    });
    let Some(best) = best else {
        *slot = None;
        return None;
    };
    let current = slot.and_then(|held| candidates.iter().find(|c| c.unit == held.get()));
    let gain = current
        .map(|current| f64::from((current.distance - best.distance) / current.distance.max(1.0)));
    let emergency = current.is_some_and(|current| best.tier > current.tier);
    choose(slot, FOCUS_HOLD, frame, best.unit, gain, emergency);
    let held = slot.map(|held| held.get());
    candidates.iter().copied().find(|c| Some(c.unit) == held)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn focus(unit: UnitId, tier: u8, distance: f32) -> Focus {
        Focus {
            unit,
            tier,
            distance,
        }
    }

    #[test]
    fn a_slightly_closer_contact_does_not_steal_the_focus() {
        let mut slot = None;
        let mut pick = |candidates: &[Focus], frame| {
            retarget(&mut slot, candidates, frame).map(|focus| focus.unit)
        };
        assert_eq!(pick(&[focus(1, 1, 500.0)], 0), Some(1));
        let near = [focus(1, 1, 500.0), focus(2, 1, 400.0)];
        assert_eq!(pick(&near, 200), Some(1));
        let much_nearer = [focus(1, 1, 500.0), focus(2, 1, 200.0)];
        assert_eq!(pick(&much_nearer, 200), Some(2));
    }

    #[test]
    fn a_higher_tier_or_a_lost_target_switches_at_once() {
        let mut slot = None;
        retarget(&mut slot, &[focus(1, 1, 100.0)], 0);
        let commander = [focus(1, 1, 100.0), focus(2, 3, 900.0)];
        assert_eq!(retarget(&mut slot, &commander, 10).unwrap().unit, 2);
        assert_eq!(
            retarget(&mut slot, &[focus(1, 1, 100.0)], 20).unwrap().unit,
            1
        );
        assert!(retarget(&mut slot, &[], 30).is_none());
        assert!(slot.is_none());
    }
}
