//! A one-second snapshot for the production and construction planners.
//!
//! Recoil charges construction over time. Requiring the whole price up front
//! can lock out a unit whose cost exceeds storage. Instead, protect a small
//! working reserve and enough resources to fund the next few seconds.

use crate::native::{DefId, Native};

/// Values are in game resources and resources per second. This small value
/// is copied into decisions so all factories see the same income sample.
#[derive(Clone, Copy, Debug, Default)]
pub struct Economy {
    pub metal: f32,
    pub energy: f32,
    pub metal_income: f32,
    pub energy_income: f32,
    energy_usage: f32,
    energy_capacity: f32,
    metal_capacity: f32,
}

impl Economy {
    /// Read each team resource counter once per economic update.
    pub fn read(ai: &Native) -> Self {
        Self {
            metal: ai.balance(ai.metal),
            energy: ai.balance(ai.energy),
            metal_income: ai.income(ai.metal),
            energy_income: ai.income(ai.energy),
            energy_usage: ai.usage(ai.energy),
            energy_capacity: ai.capacity(ai.energy),
            metal_capacity: ai.capacity(ai.metal),
        }
    }

    /// Leave one builder free to add power when the current load has drained
    /// storage. Wind varies quickly, so use both stock and flow for urgency.
    pub fn low_power(self) -> bool {
        self.energy < 0.20 * self.energy_capacity && self.energy_usage >= 0.85 * self.energy_income
    }

    /// Reserve energy for new extractors, production, and the next tech step.
    /// Limits avoid filling the base with power plants on very rich maps.
    pub fn needs_power(self, advanced: bool) -> bool {
        let target = if advanced {
            (170.0 + 7.0 * self.metal_income).min(480.0)
        } else {
            (80.0 + 5.5 * self.metal_income).min(260.0)
        };
        self.energy_income < target || (self.low_power() && self.energy_income < 550.0)
    }

    /// BAR automatically throttles energy converters. Only add capacity
    /// when energy is already spilling, there is room for the resulting
    /// metal and recent production covers at least half a T1 converter.
    pub fn converter_limit(self) -> usize {
        if self.energy < 0.85 * self.energy_capacity
            || self.metal > 0.65 * self.metal_capacity
            || self.energy_income - self.energy_usage < 35.0
        {
            return 0;
        }
        // Keep the first 80 energy per second for extractors and builders.
        ((self.energy_income - 80.0) / 70.0).clamp(0.0, 6.0) as usize
    }

    /// Additional build power is useful when a factory can be fed. Hold
    /// a small reserve so drain from other projects can still be met.
    pub fn tower_limit(self) -> usize {
        if self.low_power() || self.energy_income < 85.0 || self.metal_income < 8.0 {
            0
        } else if self.metal_income >= 28.0 && self.energy_income >= 250.0 {
            3
        } else if self.metal_income >= 18.0 && self.energy_income >= 170.0 {
            2
        } else {
            1
        }
    }

    /// A second worker can develop the economy while the first builds
    /// defenses. Step up to five workers only as their income grows.
    pub fn workers(self) -> usize {
        match self.metal_income {
            m if m >= 32.0 => 5,
            m if m >= 20.0 => 4,
            m if m >= 13.0 => 3,
            m if m >= 6.0 => 2,
            _ => 1,
        }
    }

    /// Size the T1 force from both danger and income. This keeps the original
    /// close-start response while letting a distant start spend its surplus.
    pub fn force_limit(self, minimum: usize) -> usize {
        minimum
            .max((self.metal_income * 0.8).round() as usize)
            .min(24)
    }

    /// Limit the up-front commitment of an optional unit. Constructors that
    /// restore a missing production chain bypass this check in the caller.
    pub fn can_produce(self, ai: &Native, def: DefId) -> bool {
        self.can_fund(ai.cost(def, ai.metal), ai.cost(def, ai.energy))
    }

    pub(crate) fn energy_usage(self) -> f32 {
        self.energy_usage
    }

    pub(crate) fn energy_capacity(self) -> f32 {
        self.energy_capacity
    }

    pub(crate) fn metal_capacity(self) -> f32 {
        self.metal_capacity
    }

    /// Keep enough metal for an extractor. A hard cap based on storage
    /// prevents expensive aircraft or T2 units from waiting forever.
    fn can_fund(self, metal_cost: f32, energy_cost: f32) -> bool {
        self.metal >= (55.0 + 0.55 * metal_cost).min(self.metal_capacity * 0.65)
            && self.energy >= (0.15 * energy_cost).min(0.35 * self.energy_capacity)
            && !self.low_power()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn economy() -> Economy {
        Economy {
            metal: 750.0,
            energy: 900.0,
            metal_income: 12.0,
            energy_income: 150.0,
            energy_usage: 80.0,
            energy_capacity: 1000.0,
            metal_capacity: 1000.0,
        }
    }

    #[test]
    fn price_above_storage_is_fundable_but_stalls_block_optional_purchases() {
        let mut available = economy();
        assert!(available.can_fund(1800.0, 24000.0));
        available.energy = 45.0;
        available.energy_usage = 146.0;
        assert!(available.low_power());
        assert!(!available.can_fund(45.0, 200.0));
        assert!(available.needs_power(false));
    }

    #[test]
    fn only_spare_power_and_metal_headroom_justify_extra_conversion() {
        let mut funds = economy();
        assert_eq!(funds.converter_limit(), 0);
        funds.metal = 250.0;
        assert_eq!(funds.converter_limit(), 1);
        funds.energy_usage = 130.0;
        assert_eq!(funds.converter_limit(), 0);
        funds.energy_income = 800.0;
        assert_eq!(funds.converter_limit(), 6);
        funds.energy = 45.0;
        assert_eq!(funds.converter_limit(), 0);
    }

    #[test]
    fn assistance_requires_both_incomes_and_stops_expanding_during_a_power_stall() {
        let mut funds = economy();
        funds.metal_income = 7.0;
        assert_eq!(funds.tower_limit(), 0);
        funds.metal_income = 8.0;
        assert_eq!(funds.tower_limit(), 1);
        funds.metal_income = 32.0;
        assert_eq!(funds.tower_limit(), 1);
        funds.energy_income = 180.0;
        assert_eq!(funds.tower_limit(), 2);
        funds.energy_income = 270.0;
        assert_eq!(funds.tower_limit(), 3);
        funds.energy = 0.0;
        funds.energy_usage = 300.0;
        assert_eq!(funds.tower_limit(), 0);
    }

    #[test]
    fn production_scales_without_crowding_out_the_close_start_response() {
        let mut available = economy();
        assert!(!available.needs_power(false));
        assert!(available.needs_power(true));
        assert_eq!(available.workers(), 2);
        available.metal_income = 3.0;
        assert_eq!(available.force_limit(10), 10);
        assert_eq!(available.workers(), 1);
        available.metal_income = 180.0;
        assert_eq!(available.force_limit(2), 24);
        assert_eq!(available.workers(), 5);
    }
}
