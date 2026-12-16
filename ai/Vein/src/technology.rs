//! Build chains for extractor upgrades and the first air production batch.

use crate::factory::FactoryKind;
use crate::native::{DefId, Native, Site, Unit};
use crate::strategy::Deposit;
use std::collections::BTreeSet;

pub struct Technology {
    pub advanced_constructor: Option<DefId>,
    pub advanced_mex: Option<DefId>,
    pub fusion: Option<DefId>,
    pub converter: Option<DefId>,
    pub support_tower: Option<DefId>,
    pub air_factory: Option<DefId>,
    pub air_units: [Option<DefId>; 2],
    advanced_extractors: BTreeSet<DefId>,
}

impl Technology {
    /// Walk the actual menu chain once at startup. A disabled building
    /// removes only the corresponding option for this match.
    pub fn discover(
        ai: &Native,
        prefix: &str,
        kind: FactoryKind,
        tech: Option<DefId>,
        t1_constructor: DefId,
        commander: DefId,
    ) -> Self {
        let id = |suffix| ai.def(&format!("{prefix}{suffix}"));
        let advanced_options = tech.map(|def| ai.build_options(def)).unwrap_or_default();
        let (constructor_suffix, extractor_suffix) = match (kind, prefix) {
            (FactoryKind::Bot, _) => ("ack", "moho"),
            (FactoryKind::Vehicle, _) => ("acv", "moho"),
            (FactoryKind::Air, _) => ("aca", "moho"),
            (FactoryKind::Water, "leg") => ("anavyconsub", "anavalmex"),
            (FactoryKind::Water, _) => ("acsub", "uwmme"),
        };
        let advanced_constructor =
            id(constructor_suffix).filter(|def| advanced_options.contains(def));
        let advanced_menu = advanced_constructor
            .map(|def| ai.build_options(def))
            .unwrap_or_default();
        let advanced_mex =
            id(extractor_suffix).filter(|def| advanced_menu.contains(def) && ai.is_extractor(*def));
        let water = kind == FactoryKind::Water;
        let fusion = ["fus", "uwfus", "anavalfusion"]
            .into_iter()
            .filter_map(id)
            .find(|def| advanced_menu.contains(def));
        let constructor_options = ai.build_options(t1_constructor);
        let converter = id(match (prefix, water) {
            ("leg", true) => "feconv",
            ("leg", false) => "econv",
            (_, true) => "fmkr",
            (_, false) => "makr",
        })
        .filter(|def| constructor_options.contains(def));
        let support_tower = id(if water { "nanotcplat" } else { "nanotc" })
            .filter(|def| constructor_options.contains(def));
        let (factory_suffix, aircraft) = air_batch(kind, prefix);
        let air_factory = if kind == FactoryKind::Air {
            tech
        } else {
            let commander_options = ai.build_options(commander);
            id(factory_suffix)
                .filter(|def| constructor_options.contains(def) || commander_options.contains(def))
        };
        let air_options = air_factory
            .map(|def| ai.build_options(def))
            .unwrap_or_default();
        let air_units = aircraft.map(|suffix| id(suffix).filter(|def| air_options.contains(def)));
        // A transferred or armed T2 mex can cover a deposit even if this
        // factory line builds the standard model.
        let advanced_extractors = [
            "armmoho",
            "armshockwave",
            "armuwmme",
            "cormoho",
            "cormexp",
            "coruwmme",
            "legmoho",
            "legmohocon",
            "legmohoconin",
            "legmohobp",
            "leganavalmex",
        ]
        .into_iter()
        .filter_map(|name| ai.def(name))
        .filter(|&def| ai.is_extractor(def))
        .chain(advanced_mex)
        .collect();
        Self {
            advanced_constructor,
            advanced_mex,
            fusion,
            converter,
            support_tower,
            air_factory,
            air_units,
            advanced_extractors,
        }
    }

    /// Initial deposit indices whose extractors have finished upgrading.
    pub fn completed_mexes(
        &self,
        team: &[Unit],
        deposits: &[Deposit],
        initial: &[usize],
        tolerance: f32,
    ) -> BTreeSet<usize> {
        covered_deposits(
            team,
            deposits,
            initial,
            tolerance,
            &self.advanced_extractors,
        )
    }

    pub fn upgrade_site(&self, ai: &Native, old: Unit) -> Option<Site> {
        // BAR allows an upgrade to occupy the existing center and refunds
        // the old extractor after the upgraded one finishes.
        (old.ready && ai.is_extractor(old.def) && !self.advanced_extractors.contains(&old.def))
            .then(|| ai.structure_site(old))
    }
}

fn air_batch(kind: FactoryKind, prefix: &str) -> (&'static str, [&'static str; 2]) {
    match (kind, prefix) {
        (FactoryKind::Air, "arm") => ("aap", ["hawk", "pnix"]),
        (FactoryKind::Air, "cor") => ("aap", ["vamp", "hurc"]),
        (FactoryKind::Air, _) => ("aap", ["venator", "phoenix"]),
        (FactoryKind::Water, "leg") => ("splab", ["spfighter", "spbomber"]),
        (FactoryKind::Water, _) => ("plat", ["sfig", "sb"]),
        (_, "arm") => ("ap", ["fig", "thund"]),
        (_, "cor") => ("ap", ["veng", "shad"]),
        (_, _) => ("ap", ["fig", "kam"]),
    }
}

fn covered_deposits(
    team: &[Unit],
    deposits: &[Deposit],
    initial: &[usize],
    tolerance: f32,
    advanced: &BTreeSet<DefId>,
) -> BTreeSet<usize> {
    team.iter()
        .filter(|unit| unit.ready && advanced.contains(&unit.def))
        .filter_map(|unit| {
            // The nearest deposit can lie immediately across the cluster
            // boundary. An extractor there must not count toward this field.
            crate::strategy::nearest_deposit(deposits, unit.point, tolerance)
        })
        .filter(|index| initial.contains(index))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::strategy::Point;

    #[test]
    fn coverage_requires_a_finished_advanced_extractor_on_each_distinct_deposit() {
        let deposits = [0.0, 20.0].map(|x| Deposit {
            point: Point { x, z: 0.0 },
            income: 2.0,
        });
        let one = Unit {
            id: 1,
            def: 100,
            point: deposits[0].point,
            ready: true,
        };
        let two = Unit {
            id: 2,
            point: deposits[1].point,
            ready: false,
            ..one
        };
        let advanced = BTreeSet::from([100]);
        let covered = |team: &[Unit]| covered_deposits(team, &deposits, &[0, 1], 24.0, &advanced);
        assert_eq!(covered(&[one, two]), BTreeSet::from([0]));
        assert_eq!(
            covered(&[
                one,
                Unit {
                    ready: true,
                    def: 200,
                    ..two
                }
            ]),
            BTreeSet::from([0])
        );
        assert_eq!(
            covered(&[one, Unit { ready: true, ..two }]),
            BTreeSet::from([0, 1])
        );
        assert!(
            covered_deposits(
                &[Unit { ready: true, ..two }],
                &deposits,
                &[0],
                24.0,
                &advanced
            )
            .is_empty()
        );
    }

    #[test]
    fn naval_openers_use_floating_air_factories() {
        for prefix in ["arm", "cor"] {
            assert_eq!(
                air_batch(FactoryKind::Water, prefix),
                ("plat", ["sfig", "sb"])
            );
        }
        assert_eq!(
            air_batch(FactoryKind::Water, "leg"),
            ("splab", ["spfighter", "spbomber"])
        );
        assert_eq!(
            air_batch(FactoryKind::Air, "cor"),
            ("aap", ["vamp", "hurc"])
        );
    }
}
