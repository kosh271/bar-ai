//! Stick with a decision for a while.
//!
//! A planner that simply takes today's best option changes its mind whenever
//! two options trade places by a hair. Wrap such a decision in [`Held`]. It is
//! replaced only when one of these is true:
//!
//! * the held choice is no longer possible ([`Change::Lost`]),
//! * something drastic happened ([`Change::Emergency`]), or
//! * the minimum time has passed and a challenger is clearly better
//!   ([`Change::Better`]).
//!
//! Each call site decides what "drastic" and "clearly better" mean.

/// How firmly one kind of decision is held.
#[derive(Clone, Copy, Debug)]
pub struct Hold {
    /// Simulation frames before a challenger may win on merit.
    pub min_frames: i32,
    /// A challenger must be better by more than this, in the caller's units.
    pub margin: f64,
}

impl Hold {
    /// Never replaced on merit. Only a lost choice or an emergency ends it.
    pub const LOCKED: Hold = Hold {
        min_frames: i32::MAX,
        margin: f64::INFINITY,
    };
}

/// What happened when a challenger met the held choice.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Change {
    Keep,
    /// Nothing was held yet.
    First,
    Lost,
    Emergency,
    Better,
}

impl Change {
    pub fn switched(self) -> bool {
        self != Self::Keep
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Keep => "kept",
            Self::First => "first",
            Self::Lost => "lost",
            Self::Emergency => "emergency",
            Self::Better => "better",
        }
    }
}

/// Apply the rules in order. `gain` is how far the challenger beats the held
/// choice, or `None` when the held choice is no longer possible. A NaN gain
/// keeps the held choice.
pub fn judge(rule: Hold, age: i32, gain: Option<f64>, emergency: bool) -> Change {
    let Some(gain) = gain else {
        return Change::Lost;
    };
    if emergency {
        Change::Emergency
    } else if age >= rule.min_frames && gain > rule.margin {
        Change::Better
    } else {
        Change::Keep
    }
}

/// A choice and the frame it was made.
#[derive(Clone, Copy, Debug)]
pub struct Held<T> {
    value: T,
    since: i32,
}

impl<T: Copy> Held<T> {
    pub fn new(value: T, frame: i32) -> Self {
        Self {
            value,
            since: frame,
        }
    }

    pub fn get(&self) -> T {
        self.value
    }

    pub fn age(&self, frame: i32) -> i32 {
        frame.saturating_sub(self.since).max(0)
    }

    /// Keep the same decision with fresher details, such as a target that
    /// moved. The hold keeps its original start.
    pub fn refresh(&mut self, value: T) {
        self.value = value;
    }

    /// Judge a scored challenger. Any switch restarts the hold.
    pub fn offer(
        &mut self,
        rule: Hold,
        frame: i32,
        challenger: T,
        gain: Option<f64>,
        emergency: bool,
    ) -> Change {
        let change = judge(rule, self.age(frame), gain, emergency);
        if change.switched() {
            *self = Self::new(challenger, frame);
        }
        change
    }

    /// For unscored states, such as a squad's posture. Once the hold has
    /// elapsed any different state may take over.
    pub fn propose(&mut self, rule: Hold, frame: i32, next: T, emergency: bool) -> Change
    where
        T: PartialEq,
    {
        if next == self.value {
            return Change::Keep;
        }
        self.offer(rule, frame, next, Some(f64::INFINITY), emergency)
    }
}

/// [`Held::offer`] for a decision that may not have been made yet.
pub fn choose<T: Copy>(
    slot: &mut Option<Held<T>>,
    rule: Hold,
    frame: i32,
    challenger: T,
    gain: Option<f64>,
    emergency: bool,
) -> Change {
    match slot {
        Some(held) => held.offer(rule, frame, challenger, gain, emergency),
        None => {
            *slot = Some(Held::new(challenger, frame));
            Change::First
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const HOLD: Hold = Hold {
        min_frames: 100,
        margin: 0.5,
    };

    #[test]
    fn a_better_challenger_waits_for_the_hold_and_needs_a_clear_margin() {
        assert_eq!(judge(HOLD, 99, Some(10.0), false), Change::Keep);
        assert_eq!(judge(HOLD, 100, Some(0.5), false), Change::Keep);
        assert_eq!(judge(HOLD, 100, Some(0.6), false), Change::Better);
        assert_eq!(judge(HOLD, 100, Some(f64::NAN), false), Change::Keep);
        assert_eq!(
            judge(Hold::LOCKED, i32::MAX, Some(1e9), false),
            Change::Keep
        );
    }

    #[test]
    fn a_lost_choice_or_an_emergency_does_not_wait() {
        assert_eq!(judge(HOLD, 0, None, false), Change::Lost);
        assert_eq!(judge(Hold::LOCKED, 0, Some(-1.0), true), Change::Emergency);
    }

    #[test]
    fn only_a_switch_restarts_the_clock() {
        let mut held = Held::new(1, 0);
        held.refresh(2);
        assert_eq!(held.propose(HOLD, 50, 2, false), Change::Keep);
        assert_eq!(held.propose(HOLD, 50, 3, false), Change::Keep);
        assert_eq!((held.get(), held.age(50)), (2, 50));
        assert_eq!(held.propose(HOLD, 100, 3, false), Change::Better);
        assert_eq!((held.get(), held.age(100)), (3, 0));
    }
}
