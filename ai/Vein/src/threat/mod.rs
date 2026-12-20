//! Predicted threat: where enemy firepower is likely to be in the next 45
//! seconds, and how to get around it.
//!
//! There is one map per kind of target, since anti-air fire is no danger to a
//! tank and only torpedoes reach a submarine. [`contacts`] remembers
//! sightings, [`predict`] projects them over the [`grid`], and [`route`]
//! steers squads. This file is the only part that talks to the engine.

mod contacts;
mod grid;
mod predict;
mod route;

use crate::native::{DefId, Native, Unit, UnitId};
use crate::strategy::Point;
use crate::terrain::{Hull, Movement, Terrain};
use contacts::{Contacts, Track};
use grid::{Grid, Passage};
use predict::{Forecast, Mover};
use serde_json::{Value, json};
use std::collections::BTreeMap;

pub use route::{Detour, Traveller};

/// Frames between forecast rebuilds.
const REBUILD_INTERVAL: i32 = 60;

/// The kind of target a map describes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Layer {
    Air,
    Surface,
    Sea,
    Submarine,
}

impl Layer {
    pub const ALL: [Self; 4] = [Self::Air, Self::Surface, Self::Sea, Self::Submarine];

    /// The map that describes danger to this type of unit.
    pub fn of(ai: &Native, def: DefId) -> Self {
        if ai.flies(def) {
            Self::Air
        } else if ai.submarine(def) {
            Self::Submarine
        } else if ai.ship(def) {
            Self::Sea
        } else {
            Self::Surface
        }
    }

    /// Real units whose category and armor stand in for each kind of target.
    /// The surface stand-in is a hovercraft, which torpedoes cannot hit.
    fn stand_ins(self) -> [&'static str; 2] {
        match self {
            Self::Air => ["armfig", "corveng"],
            Self::Surface => ["armsh", "corsh"],
            Self::Sea => ["armroy", "corroy"],
            Self::Submarine => ["armsub", "corsub"],
        }
    }
}

/// An enemy type's usable weapons against one kind of target.
#[derive(Clone, Copy, Debug, Default)]
pub struct Weapon {
    pub range: f32,
    pub dps: f32,
}

/// How a type moves, as a key for sharing [`Passage`] maps.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Mobility {
    /// Immobile, airborne or unknown. None of these follows the terrain.
    Free,
    Surface {
        hull: Hull,
        slope: u32,
        depth: u32,
    },
}

impl Mobility {
    fn of(ai: &Native, def: DefId) -> Self {
        let surface = || {
            let hull = Hull::from_class(ai.movement_class(def)?);
            let limits = ai.movement_limits(def)?;
            Some(Self::Surface {
                hull,
                slope: limits.max_slope.to_bits(),
                depth: limits.max_depth.to_bits(),
            })
        };
        surface().unwrap_or(Self::Free)
    }

    fn passage(self, grid: Grid, terrain: Option<&Terrain>) -> Passage {
        match (self, terrain) {
            (Self::Surface { hull, slope, depth }, Some(terrain)) => {
                let movement = Movement {
                    max_slope: f32::from_bits(slope),
                    max_depth: f32::from_bits(depth),
                };
                Passage::from_terrain(grid, terrain, |i| terrain.traversable(i, hull, movement))
            }
            _ => Passage::free(grid),
        }
    }
}

struct EnemyType {
    mobility: Mobility,
    speed: f32,
    weapons: [Weapon; 4],
}

impl EnemyType {
    fn of(ai: &Native, def: DefId) -> Self {
        let weapons = Layer::ALL.map(|layer| {
            let stand_in = layer.stand_ins().into_iter().find_map(|name| ai.def(name));
            // Without a stand-in, assume every weapon applies.
            let profile = stand_in.map_or_else(
                || ai.combat_profile(def),
                |target| ai.combat_profile_against(def, target),
            );
            Weapon {
                range: profile.range,
                dps: profile.dps,
            }
        });
        Self {
            mobility: Mobility::of(ai, def),
            speed: ai.speed(def),
            weapons,
        }
    }
}

/// One team's sightings and the forecast built from them. Sightings last far
/// longer here than in the assault planner's contact list, which only tracks
/// what can be fought now; a forecast fades old ones instead of dropping them.
#[derive(Default)]
pub struct ThreatMap {
    contacts: Contacts,
    types: BTreeMap<DefId, EnemyType>,
    passages: BTreeMap<Mobility, Passage>,
    forecast: Option<Forecast>,
    version: u32,
    next_rebuild: i32,
}

impl ThreatMap {
    /// Record visible armed enemies.
    pub fn observe(&mut self, ai: &Native, armed: impl Iterator<Item = Unit>, frame: i32) {
        for unit in armed {
            let enemy = self
                .types
                .entry(unit.def)
                .or_insert_with(|| EnemyType::of(ai, unit.def));
            let track = Track {
                def: unit.def,
                point: unit.point,
                velocity: ai.velocity(unit.id),
                seen: frame,
                stationary: enemy.speed <= 0.0,
            };
            self.contacts.observe(unit.id, track);
        }
    }

    pub fn forget(&mut self, unit: UnitId) {
        self.contacts.forget(unit);
    }

    /// Rebuild the maps every couple of seconds.
    pub fn refresh(&mut self, ai: &Native, terrain: Option<&Terrain>, frame: i32) {
        if frame < self.next_rebuild {
            return;
        }
        self.next_rebuild = frame + REBUILD_INTERVAL;
        let sight = ai.line_of_sight();
        // Sight says nothing about what is under water.
        self.contacts.expire(frame, |point| {
            ai.elevation(point) >= 0.0 && sight.as_ref().is_some_and(|los| los.contains(point))
        });
        let grid = Grid::new(ai.map_size(), terrain.map(|t| t.dimensions().2));
        for enemy in self.types.values() {
            self.passages
                .entry(enemy.mobility)
                .or_insert_with(|| enemy.mobility.passage(grid, terrain));
        }
        let groups = predict::group(self.contacts.tracks(), grid, frame, |def| {
            self.types.get(&def).map_or(0.0, |enemy| enemy.speed)
        });
        self.forecast = Some(Forecast::build(grid, groups, |def| {
            let enemy = self.types.get(&def)?;
            Some(Mover {
                weapons: enemy.weapons,
                speed: enemy.speed,
                passage: self
                    .passages
                    .get(&enemy.mobility)
                    .filter(|_| enemy.mobility != Mobility::Free),
            })
        }));
        self.version = self.version.wrapping_add(1);
    }

    /// Enemy damage per second that could reach this kind of target at a point,
    /// weighted by heading, arrival time and age of the sighting.
    pub fn pressure(&self, layer: Layer, point: Point) -> f32 {
        self.forecast
            .as_ref()
            .map_or(0.0, |forecast| forecast.pressure(layer, point))
    }

    /// Compute how one of our own types moves. [`Self::detour`] returns `None`
    /// for a type that has not been prepared.
    pub fn prepare(&mut self, ai: &Native, terrain: Option<&Terrain>, def: DefId) {
        let Some(grid) = self.forecast.as_ref().map(|forecast| forecast.grid) else {
            return;
        };
        let mobility = Mobility::of(ai, def);
        self.passages
            .entry(mobility)
            .or_insert_with(|| mobility.passage(grid, terrain));
    }

    /// The next point on a safer route for a squad, or `None` if the direct
    /// way is acceptable.
    pub fn detour(
        &self,
        ai: &Native,
        def: DefId,
        squad: Traveller,
        from: Point,
        goal: Point,
        state: &mut Option<Detour>,
    ) -> Option<Point> {
        let forecast = self.forecast.as_ref()?;
        let passage = self.passages.get(&Mobility::of(ai, def))?;
        route::detour(forecast, self.version, passage, squad, from, goal, state)
    }

    /// The most threatened cells of each map, for the trace viewer.
    pub fn snapshot(&self) -> Value {
        let Some(forecast) = &self.forecast else {
            return Value::Null;
        };
        let layers: BTreeMap<_, Vec<_>> = Layer::ALL
            .into_iter()
            .map(|layer| {
                let mut cells: Vec<_> = (0..forecast.grid.len())
                    .map(|cell| (cell, forecast.cell_pressure(layer, cell)))
                    .filter(|&(_, pressure)| pressure >= 1.0)
                    .collect();
                cells.sort_by(|a, b| b.1.total_cmp(&a.1));
                let top = cells
                    .into_iter()
                    .take(200)
                    .map(|(cell, pressure)| {
                        let at = forecast.grid.center(cell);
                        [at.x, at.z, pressure.round()]
                    })
                    .collect();
                (format!("{layer:?}"), top)
            })
            .collect();
        json!({ "cell_size": forecast.grid.cell, "layers": layers })
    }
}
