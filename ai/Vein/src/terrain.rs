//! Static ground and naval terrain. World positions use X and Z coordinates.
//! Grids use row-major indices. Methods that hand out indices expect callers to
//! keep the same terrain snapshot.

use crate::strategy::{Cluster, Deposit, Point};
use serde::{Deserialize, Serialize};
use std::cmp::Reverse;
use std::collections::{BinaryHeap, VecDeque};

pub const SLOPE_SQUARE: usize = 16;
const MAX_CELLS: usize = 262_144;

#[derive(Clone, Copy, Debug)]
pub struct Movement {
    pub max_slope: f32,
    pub max_depth: f32,
}

/// Select the nearest-rank 90th percentile in place. Keep slope and depth from
/// the same unit so the result describes a real movement profile.
pub fn percentile_90(units: &mut [Movement]) -> Option<Movement> {
    if units.is_empty() {
        return None;
    }
    units.sort_by(|a, b| {
        a.max_slope
            .total_cmp(&b.max_slope)
            .then_with(|| a.max_depth.total_cmp(&b.max_depth))
    });
    let index = (units.len() * 9).div_ceil(10) - 1;
    Some(units[index])
}

/// How a surface mover treats water. Mirrors Recoil's speed-modifier classes.
#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub enum Hull {
    /// Walks or drives, fording no deeper than its limit.
    Ground,
    /// Floats over any water. Slope only matters on land.
    Hover,
    /// Needs water at least as deep as its draught.
    Ship,
}

impl Hull {
    /// From Recoil's MoveDef speed class: 0 tank, 1 bot, 2 hover, 3 ship.
    pub fn from_class(class: i32) -> Self {
        match class {
            2 => Self::Hover,
            3 => Self::Ship,
            _ => Self::Ground,
        }
    }
}

#[derive(Clone, Copy, Debug, Default, Deserialize, Serialize)]
pub struct Access {
    pub terrain: f32,
    pub metal: f32,
    pub reachable_clusters: usize,
    pub travel: f32,
}

impl Access {
    pub fn inputs(self) -> [f32; 2] {
        [self.terrain, self.metal]
    }
}

#[derive(Clone, Copy)]
struct Cell {
    slope: f32,
    depth: f32,
    highest: f32,
    mean: f32,
    area: u32,
}

pub struct Terrain {
    width: usize,
    height: usize,
    square: f32,
    area: u32,
    cells: Vec<Cell>,
}

impl Terrain {
    /// Combine Recoil's height and half-resolution slope grids. Large maps use
    /// larger cells to bound search memory. Retain the steepest slope and depth
    /// extremes so a coarse cell does not hide an impassable strip.
    pub fn from_recoil(
        width: usize,
        height: usize,
        heights: &[f32],
        slopes: &[f32],
    ) -> Option<Self> {
        let columns = width / 2;
        let rows = height / 2;
        if columns == 0
            || rows == 0
            || heights.len() != width.checked_mul(height)?
            || slopes.len() != columns.checked_mul(rows)?
        {
            return None;
        }
        let mut stride = 1;
        while columns.div_ceil(stride) * rows.div_ceil(stride) > MAX_CELLS {
            stride *= 2;
        }
        let w = columns.div_ceil(stride);
        let h = rows.div_ceil(stride);
        let mut cells = vec![
            Cell {
                slope: 0.0,
                depth: 0.0,
                highest: f32::NEG_INFINITY,
                mean: 0.0,
                area: 0
            };
            w * h
        ];
        for z in 0..rows {
            for x in 0..columns {
                let cell = &mut cells[(z / stride) * w + x / stride];
                let slope = slopes[z * columns + x];
                let i = 2 * z * width + 2 * x;
                let heights = [
                    heights[i],
                    heights[i + 1],
                    heights[i + width],
                    heights[i + width + 1],
                ];
                let min_height = heights.into_iter().fold(f32::INFINITY, f32::min);
                cell.highest = heights.into_iter().fold(cell.highest, f32::max);
                cell.slope = cell.slope.max(slope);
                cell.depth = cell.depth.max(-min_height);
                cell.mean += heights.iter().sum::<f32>();
                cell.area += 1;
            }
        }
        for cell in &mut cells {
            // Each slope sample covers four height samples.
            cell.mean /= (4 * cell.area) as f32;
        }
        Some(Self {
            width: w,
            height: h,
            square: (stride * SLOPE_SQUARE) as f32,
            area: (columns * rows) as u32,
            cells,
        })
    }

    pub(crate) fn dimensions(&self) -> (usize, usize, f32) {
        (self.width, self.height, self.square)
    }

    pub(crate) fn center(&self, index: usize) -> Point {
        Point {
            x: ((index % self.width) as f32 + 0.5) * self.square,
            z: ((index / self.width) as f32 + 0.5) * self.square,
        }
    }

    pub(crate) fn passable(&self, index: usize, movement: Movement) -> bool {
        let cell = self.cells[index];
        cell.slope <= movement.max_slope && cell.depth <= movement.max_depth
    }

    /// Whether a mover with this hull and these limits can occupy the cell.
    /// For a ship, `movement.max_depth` is the shallowest water it can use.
    pub(crate) fn traversable(&self, index: usize, hull: Hull, movement: Movement) -> bool {
        match hull {
            Hull::Ground => self.passable(index, movement),
            Hull::Hover => self.water_at_least(index, 0.0) || self.passable(index, movement),
            Hull::Ship => self.water_at_least(index, movement.max_depth),
        }
    }

    /// Downsample terrain passability into at most `max_dim` × `max_dim` cells
    /// for compact map visualization. Returns `(width, height, cell_size, rows)`.
    pub(crate) fn sample_passability_grid(
        &self,
        movement: Movement,
        max_dim: usize,
    ) -> (usize, usize, f32, Vec<String>) {
        let step = self
            .width
            .div_ceil(max_dim.max(1))
            .max(self.height.div_ceil(max_dim.max(1)))
            .max(1);
        let gw = self.width.div_ceil(step);
        let gh = self.height.div_ceil(step);
        let mut rows = Vec::with_capacity(gh);
        for gz in 0..gh {
            let mut row = String::with_capacity(gw);
            let z_start = gz * step;
            let z_end = (z_start + step).min(self.height);
            for gx in 0..gw {
                let x_start = gx * step;
                let x_end = (x_start + step).min(self.width);
                let mut open = true;
                'block: for z in z_start..z_end {
                    for x in x_start..x_end {
                        if !self.passable(z * self.width + x, movement) {
                            open = false;
                            break 'block;
                        }
                    }
                }
                row.push(if open { '1' } else { '0' });
            }
            rows.push(row);
        }
        (gw, gh, self.square * step as f32, rows)
    }

    pub(crate) fn water_at_least(&self, index: usize, depth: f32) -> bool {
        self.cells[index].highest <= -depth
    }

    /// Average ground height of a cell. Negative values lie below sea level.
    pub(crate) fn mean_height(&self, index: usize) -> f32 {
        self.cells[index].mean
    }

    /// Average height of the cell under `point`, or `None` off the map.
    pub(crate) fn height_at(&self, point: Point) -> Option<f32> {
        self.index(point).map(|index| self.mean_height(index))
    }

    pub(crate) fn area_squares(&self, index: usize) -> u32 {
        self.cells[index].area
    }

    pub(crate) fn index(&self, point: Point) -> Option<usize> {
        if !point.on_map(Point {
            x: self.width as f32 * self.square,
            z: self.height as f32 * self.square,
        }) {
            return None;
        }
        Some((point.z / self.square) as usize * self.width + (point.x / self.square) as usize)
    }

    /// Assign positive labels to connected areas. Zero denotes a blocked cell.
    /// Comparing two labels is cheaper than searching from each candidate.
    pub(crate) fn components(&self, passable: impl Fn(usize) -> bool) -> Vec<u32> {
        const UNVISITED: u32 = u32::MAX;
        let mut cells: Vec<_> = (0..self.cells.len())
            .map(|i| if passable(i) { UNVISITED } else { 0 })
            .collect();
        let mut queue = VecDeque::new();
        for start in 0..cells.len() {
            if cells[start] != UNVISITED {
                continue;
            }
            let region = start as u32 + 1;
            cells[start] = region;
            queue.push_back(start);
            while let Some(i) = queue.pop_front() {
                for neighbor in self.cardinal_neighbors(i) {
                    if cells[neighbor] == UNVISITED {
                        cells[neighbor] = region;
                        queue.push_back(neighbor);
                    }
                }
            }
        }
        cells
    }

    pub(crate) fn cardinal_neighbors(&self, i: usize) -> impl Iterator<Item = usize> {
        let x = i % self.width;
        let z = i / self.width;
        [
            (x > 0).then(|| i - 1),
            (x + 1 < self.width).then(|| i + 1),
            (z > 0).then(|| i - self.width),
            (z + 1 < self.height).then(|| i + self.width),
        ]
        .into_iter()
        .flatten()
    }

    /// Count cardinal steps from one destination. A squad can follow decreasing
    /// values from any member's position without a separate path search.
    pub(crate) fn steps_from(&self, start: usize, passable: impl Fn(usize) -> bool) -> Vec<u32> {
        let mut steps = vec![u32::MAX; self.cells.len()];
        let mut queue = VecDeque::from([start]);
        steps[start] = 0;
        while let Some(cell) = queue.pop_front() {
            for neighbor in self.cardinal_neighbors(cell) {
                if steps[neighbor] == u32::MAX && passable(neighbor) {
                    steps[neighbor] = steps[cell] + 1;
                    queue.push_back(neighbor);
                }
            }
        }
        steps
    }

    /// Find the closest acceptable cell center in a bounded search around the
    /// requested world position. Return None if the radius contains no match.
    pub(crate) fn nearest_cell(
        &self,
        point: Point,
        radius: f32,
        fits: impl Fn(usize) -> bool,
    ) -> Option<usize> {
        let center = self.index(point)?;
        let x = center % self.width;
        let z = center / self.width;
        let pad = (radius / self.square).ceil() as usize;
        (z.saturating_sub(pad)..=(z + pad).min(self.height - 1))
            .flat_map(|row| {
                (x.saturating_sub(pad)..=(x + pad).min(self.width - 1))
                    .map(move |col| row * self.width + col)
            })
            .filter(|&cell| fits(cell))
            .map(|cell| (cell, self.center(cell).distance(point)))
            .filter(|&(_, distance)| distance <= radius)
            .min_by(|a, b| a.1.total_cmp(&b.1))
            .map(|(cell, _)| cell)
    }

    /// Run a least-cost search with diagonal steps. A diagonal is legal only when
    /// both adjacent cardinal moves are possible, preventing corner cutting.
    fn distances(&self, start: Point, movement: Movement, maximum: u32) -> Vec<u32> {
        let mut distance = vec![u32::MAX; self.cells.len()];
        let passable = |i: usize| self.passable(i, movement);
        let Some(start) = self.index(start).filter(|&i| passable(i)) else {
            return distance;
        };
        let mut queue = BinaryHeap::new();
        distance[start] = 0;
        queue.push(Reverse((0, start)));
        while let Some(Reverse((cost, i))) = queue.pop() {
            if cost != distance[i] {
                continue;
            }
            let x = i % self.width;
            let z = i / self.width;
            for nz in z.saturating_sub(1)..=(z + 1).min(self.height - 1) {
                for nx in x.saturating_sub(1)..=(x + 1).min(self.width - 1) {
                    let next = nz * self.width + nx;
                    let diagonal = nx != x && nz != z;
                    // A unit cannot cross a shared corner between two blocked cells.
                    if !passable(next)
                        || (diagonal
                            && (!passable(z * self.width + nx) || !passable(nz * self.width + x)))
                    {
                        continue;
                    }
                    let next_cost = cost + if diagonal { 1_414 } else { 1_000 };
                    if next_cost <= maximum && next_cost < distance[next] {
                        distance[next] = next_cost;
                        queue.push(Reverse((next_cost, next)));
                    }
                }
            }
        }
        distance
    }

    /// Build a pairwise cost table for a small construction batch. The caller
    /// varies the order many times and reuses these same path costs.
    pub(crate) fn travel_costs(&self, points: &[Point], movement: Movement) -> Vec<Vec<f32>> {
        let anchors: Vec<_> = points
            .iter()
            .map(|&point| {
                let index = self.index(point)?;
                let x = index % self.width;
                let z = index / self.width;
                let range = (48.0 / self.square).ceil() as usize;
                (z.saturating_sub(range)..=(z + range).min(self.height - 1))
                    .flat_map(|z| {
                        (x.saturating_sub(range)..=(x + range).min(self.width - 1))
                            .map(move |x| z * self.width + x)
                    })
                    .filter(|&i| self.passable(i, movement))
                    .min_by(|&a, &b| {
                        self.center(a)
                            .distance(point)
                            .total_cmp(&self.center(b).distance(point))
                    })
            })
            .collect();
        points
            .iter()
            .enumerate()
            .map(|(from, &point)| {
                let maximum = points
                    .iter()
                    .map(|&other| point.distance(other))
                    .fold(0.0, f32::max);
                let limit = ((3.0 * maximum + 256.0) * 1_000.0 / self.square) as u32;
                let distances =
                    anchors[from].map(|i| self.distances(self.center(i), movement, limit));
                points
                    .iter()
                    .zip(&anchors)
                    .map(|(&other, &anchor)| {
                        let direct = point.distance(other);
                        match (&distances, anchor) {
                            (Some(distances), Some(index)) if distances[index] != u32::MAX => {
                                direct.max(distances[index] as f32 * self.square / 1_000.0)
                            }
                            (Some(_), Some(_)) => 3.0 * direct + 256.0,
                            _ => direct,
                        }
                    })
                    .collect()
            })
            .collect()
    }

    /// Run one search from the start and read back the cheapest reachable deposit
    /// of each cluster. Weight accessible area by the number of original slope
    /// samples so edge cells count correctly.
    pub fn measure(
        &self,
        start: Point,
        movement: Movement,
        deposits: &[Deposit],
        clusters: &[Cluster],
    ) -> Access {
        let distances = self.distances(start, movement, u32::MAX);
        let reachable_area: u32 = self
            .cells
            .iter()
            .zip(&distances)
            .filter(|(_, cost)| **cost < u32::MAX)
            .map(|(cell, _)| cell.area)
            .sum();
        let mut travel = 0.0;
        let mut reachable_clusters = 0;
        for cluster in clusters {
            let best = cluster
                .deposits
                .iter()
                .filter_map(|&index| self.index(deposits[index].point))
                .map(|cell| distances[cell])
                .filter(|&cost| cost < u32::MAX)
                .min();
            if let Some(cost) = best {
                reachable_clusters += 1;
                travel += (cost as f32 / 1_000.0) * self.square;
            }
        }
        let map_diagonal = (self.width as f32).hypot(self.height as f32) * self.square;
        let metal = if reachable_clusters == 0 {
            0.0
        } else {
            let coverage = reachable_clusters as f32 / clusters.len() as f32;
            let mean_distance = travel / reachable_clusters as f32;
            coverage / (1.0 + mean_distance / map_diagonal)
        };
        Access {
            terrain: reachable_area as f32 / self.area as f32,
            metal,
            reachable_clusters,
            travel,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::strategy::{ExtractorCost, clusters};

    #[test]
    fn percentile_uses_the_unit_at_nearest_rank() {
        let mut units = (1..=10)
            .rev()
            .map(|i| Movement {
                max_slope: i as f32,
                max_depth: 0.0,
            })
            .collect::<Vec<_>>();
        assert_eq!(percentile_90(&mut units).unwrap().max_slope, 9.0);
        assert!(percentile_90(&mut []).is_none());
    }

    #[test]
    fn a_ridge_blocks_area_and_metal_for_the_less_capable_mover() {
        let slopes = [0.0, 0.40, 0.0, 0.0, 0.40, 0.0, 0.0, 0.40, 0.0];
        let grid = Terrain::from_recoil(6, 6, &[20.0; 36], &slopes).unwrap();
        let deposits = [
            Deposit {
                point: Point { x: 8.0, z: 40.0 },
                income: 2.0,
            },
            Deposit {
                point: Point { x: 40.0, z: 8.0 },
                income: 2.0,
            },
        ];
        let fields = clusters(
            &deposits,
            20.0,
            ExtractorCost {
                metal: 50.0,
                energy: 500.0,
                build_seconds: 5.0,
                speed: 30.0,
            },
        );
        let start = Point { x: 8.0, z: 8.0 };
        let vehicle = grid.measure(
            start,
            Movement {
                max_slope: 0.10,
                max_depth: 0.0,
            },
            &deposits,
            &fields,
        );
        let bot = grid.measure(
            start,
            Movement {
                max_slope: 0.50,
                max_depth: 0.0,
            },
            &deposits,
            &fields,
        );
        assert_eq!(
            (vehicle.terrain, vehicle.reachable_clusters, vehicle.travel),
            (1.0 / 3.0, 1, 32.0)
        );
        assert_eq!(
            (bot.terrain, bot.reachable_clusters, bot.travel),
            (1.0, 2, 64.0)
        );
        assert!(bot.metal > vehicle.metal);
    }

    #[test]
    fn route_cannot_cut_a_blocked_corner_or_ignore_water_depth() {
        let mut heights = [20.0; 36];
        // The upper middle cell is deep water. An inland unit must go around it.
        heights[2] = -30.0;
        let grid = Terrain::from_recoil(6, 6, &heights, &[0.0; 9]).unwrap();
        let start = Point { x: 8.0, z: 8.0 };
        let ground = grid.distances(
            start,
            Movement {
                max_slope: 0.1,
                max_depth: 0.0,
            },
            u32::MAX,
        );
        let amphibious = grid.distances(
            start,
            Movement {
                max_slope: 0.1,
                max_depth: 40.0,
            },
            u32::MAX,
        );
        assert_eq!(ground[2], 4_000);
        assert_eq!(amphibious[2], 2_000);
    }

    #[test]
    fn sample_passability_grid_respects_max_dimension_and_obstacles() {
        let slopes = [0.0, 0.40, 0.0, 0.0, 0.40, 0.0, 0.0, 0.40, 0.0];
        let grid = Terrain::from_recoil(6, 6, &[20.0; 36], &slopes).unwrap();
        let (w, h, cell_size, rows) = grid.sample_passability_grid(
            Movement {
                max_slope: 0.10,
                max_depth: 10.0,
            },
            64,
        );
        assert_eq!((w, h, cell_size), (3, 3, 16.0));
        assert_eq!(rows, vec!["101", "101", "101"]);

        let (dw, dh, dcell, drows) = grid.sample_passability_grid(
            Movement {
                max_slope: 0.10,
                max_depth: 10.0,
            },
            2,
        );
        assert_eq!((dw, dh, dcell), (2, 2, 32.0));
        assert_eq!(drows, vec!["01", "01"]);
    }
}
