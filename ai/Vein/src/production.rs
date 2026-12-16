//! Small, fixed production menus. Resolve names and game restrictions once
//! during discovery. Picking a unit later needs only the living unit counts.
//!
//! The opening unit stays first. A sustained force adds longer-range or
//! heavier units, and air cover when aircraft have actually been spotted.
//! Each factory still issues one order at a time after its initial batch.

use crate::factory::FactoryKind;
use crate::native::{DefId, Native};

/// Optional roles allow play with unit restrictions. A missing role is
/// skipped, so one disabled model cannot stall the entire factory.
#[derive(Clone, Copy, Debug)]
pub struct Line {
    opener: Option<DefId>,
    pub main: Option<DefId>,
    support: Option<DefId>,
    cover: Option<DefId>,
}

impl Line {
    /// Resolve faction-specific suffixes against this factory's actual menu.
    /// The first two columns supply the main force and its support. The
    /// third slot is reserved for a response to observed air activity.
    pub fn discover(
        ai: &Native,
        kind: FactoryKind,
        prefix: &str,
        factory: DefId,
        advanced: bool,
    ) -> Self {
        use FactoryKind::{Air, Bot, Vehicle, Water};
        let names = match (advanced, kind, prefix) {
            (false, Vehicle, "arm") => ["stump", "art", "sam"],
            (false, Vehicle, "cor") => ["raid", "wolv", "mist"],
            (false, Vehicle, _) => ["helios", "bar", "rail"],
            (false, Bot, "arm") => ["rock", "pw", "jeth"],
            (false, Bot, "cor") => ["storm", "ak", "crash"],
            (false, Bot, _) => ["lob", "gob", "aabot"],
            // The scout cannot engage submerged structures. Bring a sub
            // in the second slot so that underwater economies are raidable.
            (false, Water, "leg") => ["navysub", "navyscout", "navyaaship"],
            (false, Water, _) => ["sub", "pt", ""],
            (false, Air, "arm") => ["thund", "fig", ""],
            (false, Air, "cor") => ["shad", "veng", ""],
            (false, Air, _) => ["kam", "fig", ""],
            (true, Vehicle, "arm") => ["bull", "mart", "york"],
            (true, Vehicle, "cor") => ["reap", "mart", "sent"],
            (true, Vehicle, _) => ["med", "amcluster", "vflak"],
            (true, Bot, "arm") => ["zeus", "fido", "aak"],
            (true, Bot, "cor") => ["can", "mort", "aak"],
            (true, Bot, _) => ["shot", "bart", "advaabot"],
            (true, Water, "leg") => ["anavycruiser", "anavyartyship", "anavyaaship"],
            (true, Water, _) => [
                "crus",
                "mship",
                if prefix == "arm" { "aas" } else { "arch" },
            ],
            // Advanced air uses the same gated menu as a secondary air plant.
            (true, Air, _) => return Self::air([None, None]),
        };
        let options = ai.build_options(factory);
        let resolve = |name: &str| {
            if name.is_empty() {
                return None;
            }
            ai.def(&format!("{prefix}{name}"))
                .filter(|id| options.contains(id))
        };
        let [main, support, cover] = names.map(resolve);
        // Early scouts have their own slot. If a scout dies quickly, the
        // reinforcement line still gets to produce the units it needs.
        let opener = match (advanced, kind, prefix) {
            (false, Vehicle, "arm") => resolve("flash"),
            (false, Vehicle, "cor") => resolve("gator"),
            (false, Bot | Air | Water, _) => support,
            _ => main,
        };
        Self {
            opener,
            main: main.or(opener.filter(|_| support.is_none())),
            support,
            cover,
        }
    }

    /// The air model supplies its initial pair in fighter, strike order.
    /// Afterward keep roughly one escort for two strike aircraft.
    pub fn air([fighter, strike]: [Option<DefId>; 2]) -> Self {
        Self {
            opener: fighter,
            main: strike,
            support: fighter,
            cover: None,
        }
    }

    /// An interceptor, naval scout or raider leaves the factory first.
    pub fn opening(self) -> Option<DefId> {
        self.opener.or(self.main).or(self.support)
    }

    /// Air constructors cannot survive repeated interception unaided.
    /// Replace a lost escort before the next worker. If both are missing,
    /// wait at least 45 seconds between emergency fighters so the plant
    /// can still restore its construction line.
    pub fn missing_escort(
        self,
        enemy_air: bool,
        workers: usize,
        frame: i32,
        count: impl Fn(DefId) -> usize,
        last_request: impl Fn(DefId) -> Option<i32>,
    ) -> Option<DefId> {
        let fighter = self.support?;
        if !enemy_air || count(fighter) > 0 {
            return None;
        }
        let recently_ordered = last_request(fighter).is_some_and(|when| frame - when < 45 * 30);
        (workers > 0 || !recently_ordered).then_some(fighter)
    }

    /// Production can fund additional workers as long as at least one
    /// combat role is present. Restrictions may disable the entire line.
    pub fn protected(self, present: impl Fn(DefId) -> bool) -> bool {
        self.opening().is_none()
            || [self.main, self.support, self.opener]
                .into_iter()
                .flatten()
                .any(present)
    }

    /// Give fast units a short window to raid before heavy opposition
    /// appears. Keeping the transition time-based ensures repeated scout
    /// losses cannot delay heavier units. Shipyards and air plants need
    /// their specialist roles from the start.
    pub fn early_line(self, kind: FactoryKind, frame: i32) -> Self {
        if frame >= 5 * 1_800
            || !matches!(kind, FactoryKind::Bot | FactoryKind::Vehicle)
            || self.opener.is_none()
            || self.opener == self.main
        {
            return self;
        }
        Self {
            main: self.opener.or(self.main),
            support: self.main,
            ..self
        }
    }

    /// Prefer missing roles over a fixed rotation. Losses change the next
    /// order automatically. The caller counts both completed units and
    /// foundations so a production order already being built counts once.
    pub fn next(
        self,
        limit: usize,
        enemy_air: bool,
        count: impl Fn(DefId) -> usize,
    ) -> Option<DefId> {
        let main = self.main.map_or(0, &count);
        let support = self.support.map_or(0, &count);
        let cover = self.cover.map_or(0, count);
        let total = main + support + cover;
        if enemy_air && main + support > 0 && cover < (main + support).div_ceil(6) {
            if let Some(def) = self.cover {
                return Some(def);
            }
        }
        if total >= limit {
            return None;
        }
        if main >= 2 * (support + 1) {
            self.support.or(self.main)
        } else {
            self.main.or(self.support)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const LINE: Line = Line {
        opener: Some(4),
        main: Some(1),
        support: Some(2),
        cover: Some(3),
    };

    #[test]
    fn losing_the_opening_scout_does_not_lock_the_factory_in_a_replacement_loop() {
        assert_eq!(LINE.opening(), Some(4));
        assert!(!LINE.protected(|_| false));
        assert_eq!(LINE.next(5, false, |_| 0), Some(1));
        assert!(LINE.protected(|def| def == 1));
        assert!(LINE.protected(|def| def == 4));
        assert!(Line::air([None, None]).protected(|_| false));
    }

    #[test]
    fn maintains_a_mix_and_can_respond_to_air_even_at_the_ground_limit() {
        let mut counts = [0; 4];
        for expected in [1, 1, 2, 1, 1, 2] {
            assert_eq!(
                LINE.next(6, false, |id| counts[id as usize]),
                Some(expected)
            );
            counts[expected as usize] += 1;
        }
        assert_eq!(LINE.next(6, false, |id| counts[id as usize]), None);
        assert_eq!(LINE.next(6, true, |id| counts[id as usize]), Some(3));
        counts[3] += 1;
        assert_eq!(LINE.next(6, true, |id| counts[id as usize]), None);
    }

    #[test]
    fn disabled_choices_do_not_block_production_or_bypass_air_opening() {
        let air = Line::air([Some(21), Some(22)]);
        assert_eq!(air.opening(), Some(21));
        assert_eq!(air.next(4, false, |id| usize::from(id == 21)), Some(22));
        assert_eq!(Line::air([Some(21), None]).next(4, false, |_| 0), Some(21));
        assert_eq!(Line::air([None, None]).next(4, false, |_| 0), None);
    }

    #[test]
    fn escorts_protect_replacement_air_workers_without_starving_the_factory() {
        let air = Line::air([Some(3), Some(4)]);
        let next = |seen, workers, fighters, elapsed| {
            air.missing_escort(seen, workers, elapsed, |_| fighters, |_| Some(0))
        };
        assert_eq!(next(false, 0, 0, 2000), None);
        assert_eq!(next(true, 0, 0, 2000), Some(3));
        assert_eq!(next(true, 0, 0, 900), None);
        assert_eq!(next(true, 1, 0, 900), Some(3));
        assert_eq!(next(true, 1, 1, 2000), None);
    }

    #[test]
    fn early_raids_have_a_deadline_and_never_replace_naval_or_air_production() {
        let first = |kind, frame| LINE.early_line(kind, frame).next(5, false, |_| 0);
        assert_eq!(first(FactoryKind::Vehicle, 4 * 1800), Some(4));
        assert_eq!(first(FactoryKind::Bot, 4 * 1800), Some(4));
        assert_eq!(first(FactoryKind::Vehicle, 5 * 1800), Some(1));
        assert_eq!(first(FactoryKind::Water, 0), Some(1));
        assert_eq!(first(FactoryKind::Air, 0), Some(1));
    }
}
