//! How hard the enemy is pressing us, as one number from 0 to 1.
//!
//! Two things count, both valued in metal: damage our units have taken, which
//! fades over a few minutes, and enemy combat units currently near what we own.

use crate::native::UnitId;
use std::collections::BTreeMap;

/// Seconds for past damage to lose half its weight.
const HALF_LIFE: f32 = 120.0;
/// Metal of damage, or of nearby enemies, that reads as a pressure of one half.
const HALF_PRESSURE: f32 = 1_000.0;

#[derive(Default)]
pub struct MilitaryPressure {
    /// Faded damage, or the nearby enemy force if that is larger.
    metal: f32,
    /// Each of our units' remaining hit points, valued in metal.
    health: BTreeMap<UnitId, f32>,
    frame: i32,
}

impl MilitaryPressure {
    /// `ours` gives each living unit's cost times its share of full health.
    /// A unit that has disappeared counts as destroyed.
    pub fn observe(
        &mut self,
        frame: i32,
        ours: impl IntoIterator<Item = (UnitId, f32)>,
        enemy_metal_nearby: f32,
    ) {
        let now: BTreeMap<_, _> = ours.into_iter().collect();
        let damage: f32 = self
            .health
            .iter()
            .map(|(unit, before)| (before - now.get(unit).copied().unwrap_or(0.0)).max(0.0))
            .sum();
        let seconds = (frame - self.frame).max(0) as f32 / 30.0;
        let faded = self.metal * 0.5_f32.powf(seconds / HALF_LIFE);
        self.metal = (faded + damage).max(enemy_metal_nearby);
        self.health = now;
        self.frame = frame;
    }

    pub fn level(&self) -> f32 {
        self.metal / (self.metal + HALF_PRESSURE)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn damage_and_losses_raise_pressure_which_then_fades() {
        let mut pressure = MilitaryPressure::default();
        pressure.observe(0, [(1, 600.0), (2, 800.0)], 0.0);
        assert_eq!(pressure.level(), 0.0);
        // Unit 1 loses 200 and unit 2 is destroyed.
        pressure.observe(30, [(1, 400.0)], 0.0);
        assert_eq!(pressure.level(), 0.5);
        pressure.observe(30 + 30 * 120, [(1, 400.0)], 0.0);
        assert!((pressure.level() - 0.333).abs() < 0.01);
    }

    #[test]
    fn healing_and_new_units_are_not_damage_and_a_nearby_army_is_felt() {
        let mut pressure = MilitaryPressure::default();
        pressure.observe(0, [(1, 100.0)], 0.0);
        pressure.observe(30, [(1, 300.0), (2, 50.0)], 0.0);
        assert_eq!(pressure.level(), 0.0);
        pressure.observe(60, [(1, 300.0), (2, 50.0)], 3_000.0);
        assert_eq!(pressure.level(), 0.75);
    }
}
