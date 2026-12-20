//! Keep a way out of the base for every factory's units.
//!
//! A factory keeps a short private doorway (see [`crate::placement`]). From
//! the end of it, a *lane* is searched for and reserved as a corridor wide
//! enough for the factory's largest product. Nothing may be built on a
//! corridor, so a lane found once stays open. Factories of one type search the
//! same cost field, which makes their lanes merge and share ground. Terrain too
//! narrow for the largest product is never part of a lane.
//!
//! "Out" means leaving the circle around the base at a point from which the
//! terrain still leads toward the enemy, so a dead-end valley doesn't count,
//! unless no route to the enemy exists, when any way out is accepted.
//! Corridors stop there, leaving the rest of the map free to build on.

use crate::placement::Rect;
use crate::strategy::Point;
use crate::terrain::{Hull, Movement, Terrain};
use std::cmp::Reverse;
use std::collections::{BTreeSet, BinaryHeap, VecDeque};

const UNREACHABLE: u32 = u32::MAX;
/// Extra cost of a lane cell whose corridor would cover part of a free metal
/// spot. It exceeds any route length, so a lane crosses a spot only when there
/// is no way round: a corridor over a spot would stop its mex being built.
const DEPOSIT_PENALTY: u32 = 100_000;
/// Half the side of the square kept around a free metal spot.
const DEPOSIT_CLEARANCE: f32 = 24.0;
/// How near an expected enemy start counts as having reached the front.
const FRONT_RADIUS: f32 = 160.0;
/// New units rally at the first lane cell this far (straight line) from the
/// lane's start, or at its end if it is shorter.
const MIN_RALLY: f32 = 352.0;

/// One product's way of moving.
#[derive(Clone, Copy, Debug)]
pub struct Surface {
    pub hull: Hull,
    pub movement: Movement,
}

impl Surface {
    pub fn passes(self, terrain: &Terrain, cell: usize) -> bool {
        terrain.traversable(cell, self.hull, self.movement)
    }
}

/// What a factory's lane must accommodate.
#[derive(Clone)]
pub struct LaneNeeds {
    /// Every ground or water product must be able to use every lane cell.
    pub surfaces: Vec<Surface>,
    /// Keep-clear distance either side: the largest product's width, so the
    /// corridor is twice as wide as that product.
    pub clearance: f32,
}

/// The circle a unit must leave to be out of the base.
#[derive(Clone, Copy, Debug)]
pub struct BaseRing {
    pub center: Point,
    pub radius: f32,
}

impl BaseRing {
    /// The radius is 60% of the distance to the nearest expected enemy start,
    /// kept within 640 to 1,360 world units (the maximum if none is known).
    pub fn new(center: Point, enemies: &[Point]) -> Self {
        let nearest = enemies
            .iter()
            .map(|enemy| center.distance(*enemy))
            .fold(f32::INFINITY, f32::min);
        Self {
            center,
            radius: (0.6 * nearest).clamp(640.0, 1_360.0),
        }
    }

    fn contains(self, point: Point) -> bool {
        self.center.distance(point) <= self.radius
    }
}

/// Whether a building keeps a lane from using the cell centred at `center`.
/// Corridors are built from the same squares, so a footprint that overlaps no
/// corridor blocks no lane cell.
fn blocks(obstacle: Rect, center: Point, clearance: f32) -> bool {
    obstacle.overlaps(Rect::around(center, clearance, clearance))
}

/// Cells where the largest product fits and every product can travel.
fn open_cells(terrain: &Terrain, needs: &LaneNeeds) -> Vec<bool> {
    let (width, height, square) = terrain.dimensions();
    let passable: Vec<bool> = (0..width * height)
        .map(|cell| needs.surfaces.iter().all(|s| s.passes(terrain, cell)))
        .collect();
    // Cells either side of the centre line that the product also covers.
    let reach = (needs.clearance / square / 2.0).floor() as usize;
    // Erode along rows, then along columns, which covers the whole square.
    let narrow = |open: &[bool], along: usize, stride: usize| -> Vec<bool> {
        (0..open.len())
            .map(|cell| {
                let at = cell / stride % along;
                let first = cell - at.min(reach) * stride;
                let last = cell + (along - 1 - at).min(reach) * stride;
                (first..=last).step_by(stride).all(|other| open[other])
            })
            .collect()
    };
    narrow(&narrow(&passable, width, 1), height, width)
}

/// Cells whose centres a lane may not use because of `area`.
fn covered(terrain: &Terrain, area: Rect, clearance: f32) -> impl Iterator<Item = usize> {
    let (width, height, square) = terrain.dimensions();
    let span = move |low: f32, high: f32, limit: usize| {
        let first = ((low - clearance) / square).floor().max(0.0) as usize;
        let last = ((high + clearance) / square).ceil().max(0.0) as usize;
        first..last.min(limit)
    };
    span(area.min.z, area.max.z, height)
        .flat_map(move |z| span(area.min.x, area.max.x, width).map(move |x| z * width + x))
        .filter(move |&cell| blocks(area, terrain.center(cell), clearance))
}

/// Steps from each open cell outside the ring to the nearest goal, never
/// crossing the base. A plain breadth-first search: every step costs the same.
fn steps_outside(terrain: &Terrain, ring: BaseRing, open: &[bool], goals: &[usize]) -> Vec<u32> {
    let mut steps = vec![UNREACHABLE; open.len()];
    for &goal in goals {
        steps[goal] = 0;
    }
    let mut queue: VecDeque<usize> = goals.iter().copied().collect();
    while let Some(cell) = queue.pop_front() {
        for next in terrain.cardinal_neighbors(cell) {
            if steps[next] == UNREACHABLE && open[next] && !ring.contains(terrain.center(next)) {
                steps[next] = steps[cell] + 1;
                queue.push_back(next);
            }
        }
    }
    steps
}

/// Cost fields shared by all factories of one type.
pub struct FactoryLanes {
    clearance: f32,
    ring: BaseRing,
    /// Cells the terrain lets every product use.
    open: Vec<bool>,
    /// Cells just outside the ring, each with its path length to the goals:
    /// the enemy starts, or every outside cell if those can't be reached.
    exits: Vec<(usize, u32)>,
    /// Per cell inside the ring, the cost of leaving from it around the current
    /// buildings: steps, metal spot penalties and the exit's path length.
    escape: Vec<u32>,
}

impl FactoryLanes {
    /// Lanes lead toward the expected enemy starts where terrain allows, and
    /// otherwise just out of the base. `None` if no terrain borders the base
    /// for these movers: such a factory gets no lane to protect.
    pub fn new(
        terrain: &Terrain,
        ring: BaseRing,
        enemies: &[Point],
        needs: LaneNeeds,
    ) -> Option<Self> {
        let open = open_cells(terrain, &needs);
        let outside: Vec<usize> = (0..open.len())
            .filter(|&cell| open[cell] && !ring.contains(terrain.center(cell)))
            .collect();
        let near_enemy = |&cell: &usize| {
            let point = terrain.center(cell);
            enemies.iter().any(|e| e.distance(point) <= FRONT_RADIUS)
        };
        let front: Vec<usize> = outside.iter().copied().filter(near_enemy).collect();
        let toward =
            |goals: &[usize]| Self::leading_to(terrain, ring, &open, goals, needs.clearance);
        toward(&front)
            .filter(|lanes| !lanes.cuts_off_home(terrain))
            .or_else(|| toward(&outside))
    }

    /// `None` if nothing just outside the base leads to `goals`.
    fn leading_to(
        terrain: &Terrain,
        ring: BaseRing,
        open: &[bool],
        goals: &[usize],
        clearance: f32,
    ) -> Option<Self> {
        let (_, _, square) = terrain.dimensions();
        let onward = steps_outside(terrain, ring, open, goals);
        let exits: Vec<_> = (0..open.len())
            .filter(|&cell| onward[cell] != UNREACHABLE)
            .filter(|&cell| {
                let distance = ring.center.distance(terrain.center(cell));
                distance > ring.radius && distance <= ring.radius + 2.0 * square
            })
            .map(|cell| (cell, onward[cell]))
            .collect();
        if exits.is_empty() {
            return None;
        }
        let mut lanes = Self {
            clearance,
            ring,
            open: open.to_vec(),
            exits,
            escape: Vec::new(),
        };
        lanes.refresh(terrain, &[], &[]);
        Some(lanes)
    }

    /// Whether the home cell is usable yet cannot reach any exit. Factories
    /// well away from home, such as shipyards, are judged when traced.
    fn cuts_off_home(&self, terrain: &Terrain) -> bool {
        let home = terrain.nearest_cell(self.ring.center, self.ring.radius * 0.5, |c| self.open[c]);
        home.is_some_and(|home| self.escape[home] == UNREACHABLE)
    }

    pub fn clearance(&self) -> f32 {
        self.clearance
    }

    /// Recompute the ways out around the current buildings and reservations,
    /// keeping clear of free metal spots wherever possible.
    pub fn refresh(&mut self, terrain: &Terrain, obstacles: &[Rect], free_deposits: &[Point]) {
        let (width, height, _) = terrain.dimensions();
        let clearance = self.clearance;
        let mut blocked = vec![false; width * height];
        for &obstacle in obstacles {
            for cell in covered(terrain, obstacle, clearance) {
                blocked[cell] = true;
            }
        }
        let mut price = vec![1; width * height];
        for &spot in free_deposits {
            let keep = Rect::around(spot, DEPOSIT_CLEARANCE, DEPOSIT_CLEARANCE);
            for cell in covered(terrain, keep, clearance) {
                price[cell] = 1 + DEPOSIT_PENALTY;
            }
        }
        let exits: Vec<_> = self
            .exits
            .iter()
            .copied()
            .filter(|&(cell, _)| !blocked[cell])
            .collect();
        let (open, ring) = (&self.open, self.ring);
        self.escape = flood(terrain, &exits, |cell| {
            let usable = open[cell] && !blocked[cell] && ring.contains(terrain.center(cell));
            usable.then(|| price[cell])
        });
    }

    /// Follow the cost field from the end of a doorway to a way out. `heading`
    /// is the factory's facing as grid steps, used to keep the lane straight.
    pub fn trace(&self, terrain: &Terrain, start: Point, heading: (i32, i32)) -> Option<Lane> {
        // A doorway that already ends outside the base needs no way out.
        if !self.ring.contains(start) {
            return Some(Lane {
                cells: vec![terrain.index(start)?],
                rally: start,
            });
        }
        let routed = |cell: usize| self.escape[cell] != UNREACHABLE;
        let mut cell = terrain
            .index(start)
            .filter(|&cell| routed(cell))
            .or_else(|| terrain.nearest_cell(start, 24.0, routed))?;
        let (width, _, _) = terrain.dimensions();
        let mut cells = vec![cell];
        let mut heading = heading;
        while self.ring.contains(terrain.center(cell)) {
            let cost = self.escape[cell];
            let next = terrain
                .cardinal_neighbors(cell)
                .filter(|&next| self.escape[next] < cost)
                .min_by_key(|&next| {
                    let turn = step(width, cell, next) != heading;
                    (self.escape[next], turn)
                });
            let Some(next) = next else { break };
            heading = step(width, cell, next);
            cell = next;
            cells.push(cell);
        }
        let start = terrain.center(cells[0]);
        let far_enough = |&&cell: &&usize| {
            let point = terrain.center(cell);
            point.distance(start) >= MIN_RALLY
        };
        let rally = cells.iter().find(far_enough).unwrap_or(&cell);
        Some(Lane {
            rally: terrain.center(*rally),
            cells,
        })
    }
}

fn step(width: usize, from: usize, to: usize) -> (i32, i32) {
    (
        (to % width) as i32 - (from % width) as i32,
        (to / width) as i32 - (from / width) as i32,
    )
}

/// Dijkstra over cardinal neighbors. `enter` gives the cost of stepping into a
/// cell, or `None` if it cannot be entered.
fn flood(
    terrain: &Terrain,
    sources: &[(usize, u32)],
    enter: impl Fn(usize) -> Option<u32>,
) -> Vec<u32> {
    let (width, height, _) = terrain.dimensions();
    let mut cost = vec![UNREACHABLE; width * height];
    let mut queue = BinaryHeap::new();
    for &(cell, value) in sources {
        cost[cell] = value;
        queue.push(Reverse((value, cell)));
    }
    while let Some(Reverse((value, cell))) = queue.pop() {
        if value != cost[cell] {
            continue;
        }
        for next in terrain.cardinal_neighbors(cell) {
            let Some(price) = enter(next) else { continue };
            let total = value.saturating_add(price);
            if total < cost[next] {
                cost[next] = total;
                queue.push(Reverse((total, next)));
            }
        }
    }
    cost
}

/// A route out of the base, as adjacent terrain cells.
pub struct Lane {
    cells: Vec<usize>,
    pub rally: Point,
}

impl Lane {
    /// The ground to keep clear, one rectangle per straight run. It stops
    /// where it joins a corridor already in `claimed`, which protects the rest.
    pub fn corridor(
        &self,
        terrain: &Terrain,
        clearance: f32,
        claimed: &mut BTreeSet<usize>,
    ) -> Vec<Rect> {
        let (width, _, _) = terrain.dimensions();
        let fresh = self
            .cells
            .iter()
            .position(|cell| claimed.contains(cell))
            .map_or(self.cells.len(), |join| join + 1);
        let cells = &self.cells[..fresh];
        claimed.extend(cells);
        let cover = |from: usize, to: usize| {
            let (a, b) = (terrain.center(cells[from]), terrain.center(cells[to]));
            Rect {
                min: Point {
                    x: a.x.min(b.x) - clearance,
                    z: a.z.min(b.z) - clearance,
                },
                max: Point {
                    x: a.x.max(b.x) + clearance,
                    z: a.z.max(b.z) + clearance,
                },
            }
        };
        let mut rects = Vec::new();
        let mut run = 0;
        for i in 1..cells.len() {
            let turns = i + 1 < cells.len()
                && step(width, cells[i - 1], cells[i]) != step(width, cells[i], cells[i + 1]);
            if turns || i + 1 == cells.len() {
                rects.push(cover(run, i));
                run = i;
            }
        }
        if rects.is_empty() && !cells.is_empty() {
            rects.push(cover(0, 0));
        }
        rects
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 1024 x 1024 world units in 16-unit cells, flat unless edited.
    fn ground(edit: impl Fn(usize, usize) -> (f32, f32)) -> Terrain {
        let mut slopes = vec![0.0; 64 * 64];
        let mut heights = vec![10.0; 128 * 128];
        for z in 0..64 {
            for x in 0..64 {
                let (slope, height) = edit(x, z);
                slopes[z * 64 + x] = slope;
                for (dx, dz) in [(0, 0), (1, 0), (0, 1), (1, 1)] {
                    heights[(2 * z + dz) * 128 + 2 * x + dx] = height;
                }
            }
        }
        Terrain::from_recoil(128, 128, &heights, &slopes).unwrap()
    }

    const BOT: Surface = Surface {
        hull: Hull::Ground,
        movement: Movement {
            max_slope: 0.3,
            max_depth: 12.0,
        },
    };
    const HOME: Point = Point { x: 200.0, z: 520.0 };
    const ENEMY: [Point; 1] = [Point {
        x: 1_000.0,
        z: 520.0,
    }];
    const RING: BaseRing = BaseRing {
        center: HOME,
        radius: 400.0,
    };
    const DOOR: Point = Point { x: 328.0, z: 520.0 };
    const EAST: (i32, i32) = (1, 0);

    fn lanes(terrain: &Terrain, surface: Surface, clearance: f32) -> Option<FactoryLanes> {
        let needs = LaneNeeds {
            surfaces: vec![surface],
            clearance,
        };
        let mut lanes = FactoryLanes::new(terrain, RING, &ENEMY, needs)?;
        lanes.refresh(terrain, &[], &[]);
        Some(lanes)
    }

    fn corridor(terrain: &Terrain, lanes: &FactoryLanes) -> Option<Vec<Rect>> {
        let lane = lanes.trace(terrain, DOOR, EAST)?;
        Some(lane.corridor(terrain, lanes.clearance(), &mut BTreeSet::new()))
    }

    #[test]
    fn each_hull_has_its_own_idea_of_water() {
        let deep_and_steep = ground(|_, _| (0.6, -40.0));
        let movement = BOT.movement;
        let surface = |hull| Surface { hull, movement };
        assert!(surface(Hull::Hover).passes(&deep_and_steep, 0));
        assert!(surface(Hull::Ship).passes(&deep_and_steep, 0));
        assert!(!surface(Hull::Ground).passes(&deep_and_steep, 0));
        let steep_land = ground(|_, _| (0.6, 10.0));
        assert!(!surface(Hull::Hover).passes(&steep_land, 0));
    }

    #[test]
    fn a_straight_lane_leaves_the_base_in_one_piece() {
        let open = ground(|_, _| (0.0, 10.0));
        let lanes = lanes(&open, BOT, 32.0).unwrap();
        let rects = corridor(&open, &lanes).unwrap();
        assert_eq!(rects.len(), 1);
        assert!(rects[0].max.x > HOME.x + RING.radius);
        // The lane is shorter than MIN_RALLY, so units rally at its end.
        let rally = lanes.trace(&open, DOOR, EAST).unwrap().rally;
        assert!(rally.x > HOME.x + RING.radius && rally.x < DOOR.x + MIN_RALLY);
    }

    #[test]
    fn a_lane_uses_a_gap_only_if_its_units_fit_and_nothing_fills_it() {
        // A cliff across x = 448 with a gap 96 units wide. The open ground
        // north and south of home is a dead end: only the gap leads onward.
        let walled = ground(|x, z| {
            let wall = x == 28 && !(22..28).contains(&z);
            (if wall { 1.0 } else { 0.0 }, 10.0)
        });
        let gap = Point { x: 456.0, z: 400.0 };
        let in_gap = Rect::around(gap, 24.0, 24.0);
        let crosses = |rects: &[Rect]| rects.iter().any(|&rect| rect.overlaps(in_gap));
        let mut through = lanes(&walled, BOT, 32.0).unwrap();
        assert!(crosses(&corridor(&walled, &through).unwrap()));
        // Too wide for the gap: the lane leaves the base on this side of it.
        let wide = lanes(&walled, BOT, 112.0).unwrap();
        let rects = corridor(&walled, &wide).unwrap();
        assert!(rects.iter().all(|rect| rect.max.x - 112.0 < 448.0));
        through.refresh(&walled, &[Rect::around(gap, 8.0, 56.0)], &[]);
        assert!(corridor(&walled, &through).is_none());
    }

    #[test]
    fn a_lane_goes_round_a_free_metal_spot() {
        let open = ground(|_, _| (0.0, 10.0));
        let mut lanes = lanes(&open, BOT, 32.0).unwrap();
        let spot = Point { x: 456.0, z: 520.0 };
        let mex = Rect::around(spot, DEPOSIT_CLEARANCE, DEPOSIT_CLEARANCE);
        let crosses = |rects: &[Rect]| rects.iter().any(|&rect| rect.overlaps(mex));
        assert!(crosses(&corridor(&open, &lanes).unwrap()));
        lanes.refresh(&open, &[], &[spot]);
        assert!(!crosses(&corridor(&open, &lanes).unwrap()));
    }

    #[test]
    fn a_doorway_ending_outside_the_base_is_already_out() {
        let open = ground(|_, _| (0.0, 10.0));
        let lanes = lanes(&open, BOT, 32.0).unwrap();
        let beyond = Point { x: 800.0, z: 520.0 };
        let lane = lanes.trace(&open, beyond, EAST).unwrap();
        assert_eq!(lane.rally, beyond);
        let rects = lane.corridor(&open, 32.0, &mut BTreeSet::new());
        assert_eq!(rects.len(), 1);
    }

    #[test]
    fn a_second_lane_adds_only_its_own_approach_to_the_shared_trunk() {
        let open = ground(|_, _| (0.0, 10.0));
        let lanes = lanes(&open, BOT, 32.0).unwrap();
        let mut claimed = BTreeSet::new();
        let first = lanes.trace(&open, DOOR, EAST).unwrap();
        first.corridor(&open, 32.0, &mut claimed);
        let size = claimed.len();
        let behind = Point { x: 280.0, z: 520.0 };
        let second = lanes.trace(&open, behind, EAST).unwrap();
        second.corridor(&open, 32.0, &mut claimed);
        assert_eq!(claimed.len(), size + 3);
    }

    #[test]
    fn building_beside_corridors_never_seals_the_base() {
        let open = ground(|_, _| (0.0, 10.0));
        let mut lanes = lanes(&open, BOT, 32.0).unwrap();
        let mut built = Vec::new();
        // Pack footprints wherever no corridor forbids them.
        for i in 0..400_u32 {
            let spot = Point {
                x: (i * 137 % 1_000) as f32 + 12.0,
                z: (i * 251 % 1_000) as f32 + 12.0,
            };
            let footprint = Rect::around(spot, 40.0, 40.0);
            if Rect::around(DOOR, 64.0, 64.0).overlaps(footprint) {
                continue;
            }
            let rects = corridor(&open, &lanes).expect("a lane must remain");
            if rects.iter().any(|&rect| rect.overlaps(footprint)) {
                continue;
            }
            built.push(footprint);
            lanes.refresh(&open, &built, &[]);
        }
        assert!(built.len() > 50);
        assert!(corridor(&open, &lanes).is_some());
    }
}
