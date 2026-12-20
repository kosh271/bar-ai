//! Where each armed enemy was last seen and which way it was going.

use crate::native::{DefId, UnitId};
use crate::strategy::Point;
use std::collections::BTreeMap;

/// A mobile unit unseen for this long no longer informs the forecast.
const MOBILE_MEMORY: i32 = 60 * 30;
/// Turrets stay until destroyed or seen to be gone, within ten minutes.
const STATIC_MEMORY: i32 = 10 * 60 * 30;
/// A unit seen again within this many frames has its new velocity averaged with
/// the previous one, which damps circling aircraft.
const SMOOTHING_GAP: i32 = 60;

#[derive(Clone, Copy, Debug)]
pub struct Track {
    pub def: DefId,
    pub point: Point,
    /// World units per second.
    pub velocity: Point,
    pub seen: i32,
    pub stationary: bool,
}

#[derive(Default)]
pub struct Contacts {
    tracks: BTreeMap<UnitId, Track>,
}

impl Contacts {
    pub fn observe(&mut self, unit: UnitId, mut track: Track) {
        if let Some(old) = self.tracks.get(&unit).filter(|old| {
            // Recoil reuses IDs, so a new type means a new unit.
            old.def == track.def && track.seen - old.seen <= SMOOTHING_GAP
        }) {
            track.velocity = Point {
                x: 0.5 * (old.velocity.x + track.velocity.x),
                z: 0.5 * (old.velocity.z + track.velocity.z),
            };
        }
        self.tracks.insert(unit, track);
    }

    pub fn forget(&mut self, unit: UnitId) {
        self.tracks.remove(&unit);
    }

    /// Drop stale tracks. `seen_empty` reports that we can see a spot now.
    pub fn expire(&mut self, frame: i32, seen_empty: impl Fn(Point) -> bool) {
        self.tracks.retain(|_, track| {
            let age = frame - track.seen;
            if track.stationary {
                age <= STATIC_MEMORY && (age == 0 || !seen_empty(track.point))
            } else {
                age <= MOBILE_MEMORY
            }
        });
    }

    pub fn tracks(&self) -> impl Iterator<Item = &Track> {
        self.tracks.values()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn track(def: DefId, vx: f32, seen: i32, stationary: bool) -> Track {
        Track {
            def,
            point: Point { x: 0.0, z: 0.0 },
            velocity: Point { x: vx, z: 0.0 },
            seen,
            stationary,
        }
    }

    #[test]
    fn velocity_is_smoothed_until_the_id_changes_type() {
        let mut contacts = Contacts::default();
        contacts.observe(1, track(7, 100.0, 0, false));
        contacts.observe(1, track(7, 0.0, 30, false));
        assert_eq!(contacts.tracks().next().unwrap().velocity.x, 50.0);
        contacts.observe(1, track(8, 10.0, 60, false));
        assert_eq!(contacts.tracks().next().unwrap().velocity.x, 10.0);
    }

    #[test]
    fn mobile_units_fade_and_turrets_wait_to_be_disproved() {
        let mut contacts = Contacts::default();
        contacts.observe(1, track(7, 0.0, 0, false));
        contacts.observe(2, track(9, 0.0, 0, true));
        contacts.expire(MOBILE_MEMORY + 1, |_| false);
        assert_eq!(contacts.tracks().count(), 1);
        contacts.expire(MOBILE_MEMORY + 2, |_| true);
        assert_eq!(contacts.tracks().count(), 0);
    }
}
