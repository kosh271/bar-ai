//! Connect [`crate::egress`] to the base: which factories need lanes, what
//! stands in their way, and which ground planners must leave clear.

use super::{Survey, World};
use crate::egress::{FactoryLanes, LaneNeeds, Surface};
use crate::native::{DefId, Native};
use crate::placement::{Exit, ExitMovement, Rect};
use std::collections::{BTreeMap, BTreeSet};

/// Flying products need no lane, and a factory with only those has no needs.
fn lane_needs(movers: &[ExitMovement]) -> Option<LaneNeeds> {
    let surfaced: Vec<(f32, Surface)> = movers
        .iter()
        .filter_map(|mover| Some((mover.width, mover.surface?)))
        .collect();
    let clearance = surfaced.iter().map(|&(width, _)| width).reduce(f32::max)?;
    Some(LaneNeeds {
        surfaces: surfaced.into_iter().map(|(_, surface)| surface).collect(),
        clearance,
    })
}

impl Survey {
    /// Update every factory type's ways out, then the corridors that follow
    /// from them. Run once per planning tick, before any building is chosen.
    pub(super) fn refresh_lanes(&mut self, ai: &Native, world: &World) {
        let Some(terrain) = &self.terrain else {
            return;
        };
        let types: BTreeSet<DefId> = [
            Some(self.kit.factory),
            self.kit.tech,
            self.technology.air_factory,
        ]
        .into_iter()
        .flatten()
        .chain(self.exits().map(|exit| exit.factory))
        .collect();
        let mut obstacles = ai.structures(self.ring.center, self.ring.radius + 256.0);
        obstacles.extend(self.solid_reservations());
        obstacles.extend(self.initial_upgrade_space(ai));
        let free_deposits: Vec<_> = self
            .spots
            .iter()
            .zip(&world.occupied)
            .filter(|&(_, &occupied)| !occupied)
            .map(|(spot, _)| spot.point)
            .collect();
        for def in types {
            let lanes = self.lanes.entry(def).or_insert_with(|| {
                let needs = lane_needs(&ai.factory_movers(def))?;
                let lanes = FactoryLanes::new(terrain, self.ring, &self.expected, needs);
                if lanes.is_none() {
                    ai.log(&format!(
                        "no terrain leads out of base for {}",
                        ai.name(def)
                    ));
                }
                lanes
            });
            if let Some(lanes) = lanes {
                lanes.refresh(terrain, &obstacles, &free_deposits);
            }
        }
        self.corridors = self.trace_corridors();
    }

    /// Exits of finished factories and of those still on order.
    fn exits(&self) -> impl Iterator<Item = &Exit> {
        self.factory_exits.values().chain(
            self.work
                .values()
                .chain(&self.commander_queue)
                .filter_map(|work| work.exit.as_ref()),
        )
    }

    /// Ground that other buildings have claimed: queued footprints and the
    /// remaining slots of a defense layout.
    pub(super) fn solid_reservations(&self) -> Vec<Rect> {
        self.work
            .values()
            .chain(&self.commander_queue)
            .filter_map(|work| work.footprint)
            .chain(self.defense_pending.iter().map(|build| build.footprint))
            .collect()
    }

    /// The doorways directly in front of factories.
    pub(super) fn doorways(&self) -> Vec<Rect> {
        self.exits().map(|exit| exit.area).collect()
    }

    fn trace_corridors(&self) -> Vec<Rect> {
        // Factories of one type share a set of claimed cells, so a shared
        // trunk is listed once.
        let mut claimed: BTreeMap<DefId, BTreeSet<usize>> = BTreeMap::new();
        self.exits()
            .flat_map(|exit| self.corridor_of(exit, claimed.entry(exit.factory).or_default()))
            .collect()
    }

    /// The part of one factory's lane not already in `claimed`.
    pub(super) fn corridor_of(&self, exit: &Exit, claimed: &mut BTreeSet<usize>) -> Vec<Rect> {
        let lanes = self.lanes.get(&exit.factory).and_then(Option::as_ref);
        let Some((terrain, lanes)) = self.terrain.as_ref().zip(lanes) else {
            return Vec::new();
        };
        lanes
            .trace(terrain, exit.start, exit.heading())
            .map_or_else(Vec::new, |lane| {
                lane.corridor(terrain, lanes.clearance(), claimed)
            })
    }
}
