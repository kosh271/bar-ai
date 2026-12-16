//! Shared terrain queries for squads, construction and expansion.
//!
//! The survey's terrain snapshot is immutable. A connected-component
//! label therefore lasts for the match. We re-read the unit's starting
//! label for each query because transports can cross a region boundary.

use crate::native::{DefId, Native};
use crate::strategy::Point;
use crate::terrain::Terrain;
use std::collections::BTreeMap;

/// Build one region map per unit definition on first use. None is cached
/// for aircraft and unknown movement classes as well.
#[derive(Default)]
pub struct RegionCache {
    by_definition: BTreeMap<DefId, Option<Vec<u32>>>,
}

impl RegionCache {
    /// The lifetime 'a prevents the returned view from outliving either
    /// the cache or the terrain. The label array stays in the cache.
    pub fn at<'a>(
        &'a mut self,
        ai: &Native,
        terrain: Option<&'a Terrain>,
        def: DefId,
        from: Point,
    ) -> Navigation<'a> {
        let cells = terrain.and_then(|terrain| {
            self.by_definition
                .entry(def)
                .or_insert_with(|| {
                    let naval = ai.movement_class(def)? == 3;
                    let movement = ai.movement_limits(def)?;
                    Some(terrain.components(|cell| {
                        if naval {
                            terrain.water_at_least(cell, movement.max_depth)
                        } else {
                            terrain.passable(cell, movement)
                        }
                    }))
                })
                .as_deref()
        });
        Navigation::new(terrain, cells, from)
    }
}

/// A read-only view of the connected region containing one unit. An absent
/// surface means flight or no usable engine sample, so Recoil decides.
pub struct Navigation<'a> {
    surface: Option<(&'a Terrain, &'a [u32], u32)>,
}

/// Reverse distance field for the current destination. The squad owns it
/// across updates, so a detour costs one flood fill per obstructed goal.
pub struct Route {
    goal: usize,
    steps: Vec<u32>,
}

impl<'a> Navigation<'a> {
    fn new(terrain: Option<&'a Terrain>, cells: Option<&'a [u32]>, from: Point) -> Self {
        let surface = terrain.zip(cells).and_then(|(terrain, cells)| {
            let cell = terrain
                .index(from)
                .filter(|&cell| cells[cell] != 0)
                .or_else(|| terrain.nearest_cell(from, 72.0, |i| cells[i] != 0))?;
            Some((terrain, cells, cells[cell]))
        });
        Self { surface }
    }

    /// Require membership in the starting region, including on islands.
    pub fn can_move(&self, point: Point) -> bool {
        self.surface.is_none_or(|(terrain, cells, region)| {
            terrain
                .index(point)
                .is_some_and(|cell| cells[cell] == region)
        })
    }

    /// A ship can attack a beach from water and a constructor can build
    /// over a ridge from a nearby passable cell. Return the closest such cell.
    pub fn approach(&self, point: Point, reach: f32) -> Option<Point> {
        if self.can_move(point) {
            return Some(point);
        }
        let (terrain, cells, region) = self.surface?;
        terrain
            .nearest_cell(point, reach.clamp(0.0, 480.0), |cell| cells[cell] == region)
            .map(|i| terrain.center(i))
    }

    /// Look a few seconds ahead. Only build a distance field when the
    /// straight segment is obstructed. Stop the local waypoint at a turn.
    pub fn guide(&self, from: Point, goal: Point, route: &mut Option<Route>) -> Option<Point> {
        let (terrain, cells, region) = self.surface?;
        let (_, _, square) = terrain.dimensions();
        let distance = from.distance(goal);
        let lookahead = distance.min(320.0);
        let direct = toward(from, goal, lookahead / distance.max(1.0));
        if self.clear_segment(from, direct, square) {
            return None;
        }
        let goal_cell = terrain.index(goal)?;
        let mut cell = terrain
            .index(from)
            .filter(|&cell| cells[cell] == region)
            .or_else(|| terrain.nearest_cell(from, 96.0, |cell| cells[cell] == region))?;
        if route.as_ref().is_none_or(|route| route.goal != goal_cell) {
            *route = Some(Route {
                goal: goal_cell,
                steps: terrain.steps_from(goal_cell, |cell| cells[cell] == region),
            });
        }
        let steps = &route.as_ref()?.steps;
        let mut waypoint = None;
        for _ in 0..(lookahead / square).ceil() as usize {
            let Some(next) = terrain
                .cardinal_neighbors(cell)
                .filter(|&next| steps[next] < steps[cell])
                .min_by(|&a, &b| {
                    terrain
                        .center(a)
                        .distance(goal)
                        .total_cmp(&terrain.center(b).distance(goal))
                })
            else {
                break;
            };
            let point = terrain.center(next);
            if waypoint.is_some() && !self.clear_segment(from, point, square) {
                break;
            }
            waypoint = Some(point);
            cell = next;
        }
        waypoint
    }

    fn clear_segment(&self, from: Point, to: Point, square: f32) -> bool {
        let samples = (2.0 * from.distance(to) / square).ceil() as usize;
        (1..=samples).all(|i| self.can_move(toward(from, to, i as f32 / samples as f32)))
    }
}

fn toward(from: Point, to: Point, fraction: f32) -> Point {
    Point {
        x: from.x + (to.x - from.x) * fraction,
        z: from.z + (to.z - from.z) * fraction,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::terrain::Movement;

    #[test]
    fn builders_can_reach_across_a_bank_but_cannot_walk_to_another_island() {
        let terrain = Terrain::from_recoil(32, 32, &[10.0; 1024], &[0.0; 256]).unwrap();
        let labels = terrain.components(|i| i % 16 != 7);
        let start = Point { x: 40.0, z: 72.0 };
        let across = Point { x: 200.0, z: 72.0 };
        let nav = Navigation::new(Some(&terrain), Some(&labels), start);
        assert!(!nav.can_move(across));
        assert!(nav.approach(across, 48.0).is_none());
        let bank = nav.approach(across, 120.0).unwrap();
        assert!(nav.can_move(bank));
        assert!(bank.distance(across) <= 120.0);
        let flying = Navigation::new(Some(&terrain), None, start);
        assert_eq!(flying.approach(across, 0.0), Some(across));
    }

    #[test]
    fn formation_uses_connected_path_around_a_wall() {
        let mut slopes = vec![0.0; 16 * 16];
        for z in 0..12 {
            slopes[z * 16 + 7] = 1.0;
        }
        let terrain = Terrain::from_recoil(32, 32, &[10.0; 1024], &slopes).unwrap();
        let movement = Movement {
            max_slope: 0.2,
            max_depth: 0.0,
        };
        let cells = terrain.components(|i| terrain.passable(i, movement));
        let start = Point { x: 88.0, z: 72.0 };
        let goal = Point { x: 200.0, z: 72.0 };
        let nav = Navigation::new(Some(&terrain), Some(&cells), start);
        let mut route = None;
        let turn = nav.guide(start, goal, &mut route).unwrap();
        assert!(turn.z > start.z);
        assert!(nav.clear_segment(start, turn, 16.0));
        assert_eq!(route.unwrap().goal, terrain.index(goal).unwrap());
    }
}
