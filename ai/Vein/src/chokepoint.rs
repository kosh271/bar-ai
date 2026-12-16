//! Find narrow joins between broad regions of a static ground-movement grid.

use crate::strategy::{Deposit, Point};
use crate::terrain::{Movement, Terrain};
use serde::{Deserialize, Serialize};
use std::cmp::Reverse;

const ORTHOGONAL: u32 = 10;
const DIAGONAL: u32 = 14;
const NO_CELL: usize = usize::MAX;
const PATH_PROBES: usize = 20;

#[derive(Clone, Copy)]
pub struct Limits {
    pub maximum_width: f32,
    pub minimum_side_area: f32,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            maximum_width: 256.0,
            minimum_side_area: 32_768.0,
        }
    }
}

#[derive(Clone, Copy, Debug, Default, Deserialize, Serialize)]
pub struct Approach {
    pub area: f32,
    pub metal_income: f32,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize)]
pub struct Chokepoint {
    pub center: Point,
    pub width: f32,
    pub anchors: [Point; 2],
    pub approaches: [Approach; 2],
    /// Extra ground distance around a local closure, or None if it divides the terrain.
    pub detour: Option<f32>,
    pub score: f32,
}

struct Grid<'a> {
    terrain: &'a Terrain,
    width: usize,
    height: usize,
    square: f32,
    passable: Vec<bool>,
    metal: Vec<f32>,
}

impl Grid<'_> {
    fn neighbors(&self, cell: usize) -> impl Iterator<Item = usize> {
        let x = cell % self.width;
        let z = cell / self.width;
        [
            (x > 0).then(|| cell - 1),
            (x + 1 < self.width).then(|| cell + 1),
            (z > 0).then(|| cell - self.width),
            (z + 1 < self.height).then(|| cell + self.width),
        ]
        .into_iter()
        .flatten()
    }

    fn clearance(&self) -> Vec<u32> {
        let mut distance: Vec<_> = self
            .passable
            .iter()
            .enumerate()
            .map(|(i, &open)| {
                if !open {
                    return 0;
                }
                let (x, z) = (i % self.width, i / self.width);
                let edge = (x + 1).min(self.width - x).min(z + 1).min(self.height - z);
                edge as u32 * ORTHOGONAL
            })
            .collect();
        // Two chamfer passes measure distance to blocked cells and the map edge.
        for reverse in [false, true] {
            for step in 0..distance.len() {
                let i = if reverse {
                    distance.len() - step - 1
                } else {
                    step
                };
                let x = i % self.width;
                let z = i / self.width;
                let horizontal = if reverse { x + 1 < self.width } else { x > 0 };
                let vertical = if reverse { z + 1 < self.height } else { z > 0 };
                if horizontal {
                    let neighbor = if reverse { i + 1 } else { i - 1 };
                    distance[i] = distance[i].min(distance[neighbor] + ORTHOGONAL);
                }
                if vertical {
                    let row = if reverse {
                        i + self.width
                    } else {
                        i - self.width
                    };
                    distance[i] = distance[i].min(distance[row] + ORTHOGONAL);
                    if x > 0 {
                        distance[i] = distance[i].min(distance[row - 1] + DIAGONAL);
                    }
                    if x + 1 < self.width {
                        distance[i] = distance[i].min(distance[row + 1] + DIAGONAL);
                    }
                }
            }
        }
        distance
    }

    fn square_area(&self, area: u32) -> f32 {
        let base = crate::terrain::SLOPE_SQUARE as f32;
        area as f32 * base * base
    }

    fn passage_width(&self, clearance: u32) -> f32 {
        // The distance transform measures cell centers. Subtract one cell
        // across the two sides for the approximate intervening open width.
        self.square * (2.0 * clearance as f32 / ORTHOGONAL as f32 - 1.0)
    }

    fn flood(&self, start: usize, cut: Option<Cut>) -> (Vec<u32>, Approach) {
        let mut steps = vec![u32::MAX; self.passable.len()];
        let mut queue = vec![start];
        steps[start] = 0;
        let mut area = 0;
        let mut metal_income = 0.0;
        let mut cursor = 0;
        while let Some(&cell) = queue.get(cursor) {
            cursor += 1;
            area += self.terrain.area_squares(cell);
            metal_income += self.metal[cell];
            for next in self.neighbors(cell) {
                if steps[next] == u32::MAX
                    && self.passable[next]
                    && !cut.is_some_and(|cut| cut.contains(next, self.width))
                {
                    steps[next] = steps[cell] + 1;
                    queue.push(next);
                }
            }
        }
        (
            steps,
            Approach {
                area: self.square_area(area),
                metal_income,
            },
        )
    }
}

#[derive(Clone, Copy)]
struct Cut {
    cell: usize,
    radius: usize,
}

impl Cut {
    fn contains(self, cell: usize, width: usize) -> bool {
        let dx = (cell % width).abs_diff(self.cell % width);
        let dz = (cell / width).abs_diff(self.cell / width);
        dx * dx + dz * dz <= self.radius * self.radius
    }
}

#[derive(Clone, Copy)]
struct Region {
    parent: usize,
    area: u32,
    peak: usize,
    metal: f32,
}

fn root(regions: &mut [Region], mut cell: usize) -> usize {
    while regions[cell].parent != cell {
        let parent = regions[cell].parent;
        regions[cell].parent = regions[parent].parent;
        cell = regions[cell].parent;
    }
    cell
}

struct Candidate {
    cell: usize,
    width: f32,
    peaks: [usize; 2],
    core: [Approach; 2],
}

fn candidates(grid: &Grid, clearance: &[u32], limits: Limits) -> Vec<Candidate> {
    let mut order: Vec<_> = (0..clearance.len()).filter(|&i| grid.passable[i]).collect();
    order.sort_unstable_by_key(|&i| (Reverse(clearance[i]), i));
    let mut regions = vec![
        Region {
            parent: NO_CELL,
            area: 0,
            peak: NO_CELL,
            metal: 0.0
        };
        clearance.len()
    ];
    let mut candidates = Vec::new();
    for cell in order {
        regions[cell] = Region {
            parent: cell,
            area: grid.terrain.area_squares(cell),
            peak: cell,
            metal: grid.metal[cell],
        };
        for neighbor in grid.neighbors(cell) {
            if regions[neighbor].parent == NO_CELL {
                continue;
            }
            let mut a = root(&mut regions, cell);
            let mut b = root(&mut regions, neighbor);
            if a == b {
                continue;
            }
            if regions[a].area < regions[b].area {
                std::mem::swap(&mut a, &mut b);
            }
            let (big, small) = (regions[a], regions[b]);
            let width = grid.passage_width(clearance[cell]);
            let peaks = [big.peak, small.peak];
            let wide_enough = peaks
                .iter()
                .all(|&peak| clearance[peak] >= clearance[cell] + ORTHOGONAL);
            if width <= limits.maximum_width
                && wide_enough
                && grid.square_area(small.area) >= limits.minimum_side_area
            {
                candidates.push(Candidate {
                    cell,
                    width,
                    peaks,
                    core: [big, small].map(|region| Approach {
                        area: grid.square_area(region.area),
                        metal_income: region.metal,
                    }),
                });
            }
            regions[b].parent = a;
            regions[a].area += small.area;
            regions[a].metal += small.metal;
            if clearance[small.peak] > clearance[big.peak] {
                regions[a].peak = small.peak;
            }
        }
    }
    candidates
}

/// Rank ground chokepoints for one movement type. All positions and widths are
/// in world units. The closure probe operates on an overlay of the terrain grid.
pub fn identify(
    terrain: &Terrain,
    movement: Movement,
    deposits: &[Deposit],
    limits: Limits,
) -> Vec<Chokepoint> {
    let (width, height, square) = terrain.dimensions();
    let passable: Vec<_> = (0..width * height)
        .map(|i| terrain.passable(i, movement))
        .collect();
    let total_area: u32 = passable
        .iter()
        .enumerate()
        .filter(|&(_, &open)| open)
        .map(|(i, _)| terrain.area_squares(i))
        .sum();
    if total_area == 0 {
        return Vec::new();
    }
    let mut metal = vec![0.0; passable.len()];
    for deposit in deposits {
        if let Some(cell) = terrain.index(deposit.point).filter(|&cell| passable[cell]) {
            metal[cell] += deposit.income;
        }
    }
    let total_metal: f32 = metal.iter().sum();
    let grid = Grid {
        terrain,
        width,
        height,
        square,
        passable,
        metal,
    };
    let clearance = grid.clearance();
    let mut candidates = candidates(&grid, &clearance, limits);
    let rank = |c: &Candidate| c.core[1].area / (square + c.width);
    candidates.sort_by(|a, b| {
        rank(b)
            .total_cmp(&rank(a))
            .then_with(|| a.cell.cmp(&b.cell))
    });

    let mut results: Vec<Chokepoint> = Vec::new();
    for candidate in candidates {
        let center = terrain.center(candidate.cell);
        if results.iter().any(|existing| {
            existing.center.distance(center) <= square.max(existing.width.min(candidate.width))
        }) {
            continue;
        }
        let cut = Cut {
            cell: candidate.cell,
            radius: clearance[candidate.cell].div_ceil(ORTHOGONAL) as usize,
        };
        let [a, b] = candidate.peaks;
        if cut.contains(a, width) || cut.contains(b, width) {
            continue;
        }
        let (detoured, side_a) = grid.flood(a, Some(cut));
        let (approaches, detour) = if detoured[b] == u32::MAX {
            let (_, side_b) = grid.flood(b, Some(cut));
            ([side_a, side_b], None)
        } else {
            let (direct, _) = grid.flood(a, None);
            let extra = (detoured[b] - direct[b]) as f32 * square;
            (candidate.core, Some(extra))
        };
        let smaller = approaches[0].area.min(approaches[1].area);
        let metal_share = if total_metal > 0.0 {
            (approaches[0].metal_income + approaches[1].metal_income) / total_metal
        } else {
            0.0
        };
        let closure = detour.map_or(1.0, |extra| extra / (extra + limits.maximum_width));
        let narrowness = limits.maximum_width / (candidate.width + limits.maximum_width);
        let score = (2.0 * smaller / grid.square_area(total_area))
            * (1.0 + metal_share)
            * closure
            * narrowness;
        results.push(Chokepoint {
            center,
            width: candidate.width,
            anchors: [terrain.center(a), terrain.center(b)],
            approaches,
            detour,
            score,
        });
        if results.len() == PATH_PROBES {
            break;
        }
    }
    results.sort_by(|a, b| b.score.total_cmp(&a.score));
    results
}

#[cfg(test)]
mod tests {
    use super::*;

    fn terrain(rows: &[&str]) -> Terrain {
        let width = rows[0].len() * 2;
        let height = rows.len() * 2;
        let slopes: Vec<_> = rows
            .iter()
            .flat_map(|row| row.bytes())
            .map(|cell| match cell {
                b'#' => 1.0,
                b'+' => 0.4,
                _ => 0.0,
            })
            .collect();
        Terrain::from_recoil(width, height, &vec![20.0; width * height], &slopes).unwrap()
    }

    const VEHICLE: Movement = Movement {
        max_slope: 0.2,
        max_depth: 0.0,
    };
    const BOT: Movement = Movement {
        max_slope: 0.5,
        max_depth: 0.0,
    };
    const LIMITS: Limits = Limits {
        maximum_width: 40.0,
        minimum_side_area: 2_000.0,
    };

    #[test]
    fn finds_the_escape_from_a_room_and_counts_metal_on_both_sides() {
        let grid = terrain(&[
            ".....###.....",
            ".....###.....",
            ".....###.....",
            ".............",
            ".....###.....",
            ".....###.....",
            ".....###.....",
        ]);
        let spots = [
            Deposit {
                point: grid.center(13 * 2 + 1),
                income: 2.0,
            },
            Deposit {
                point: grid.center(13 * 4 + 11),
                income: 4.0,
            },
        ];
        let chokes = identify(&grid, VEHICLE, &spots, LIMITS);
        let [choke] = chokes.as_slice() else {
            panic!("expected a single choke: {chokes:?}");
        };
        assert_eq!(choke.center.z, grid.center(13 * 3).z);
        assert_eq!(choke.width, 16.0);
        assert!(choke.detour.is_none());
        assert_ne!(choke.anchors[0], choke.anchors[1]);
        assert!(
            choke
                .approaches
                .iter()
                .all(|side| side.area >= 30.0 * 256.0)
        );
        assert_eq!(
            choke
                .approaches
                .iter()
                .map(|side| side.metal_income)
                .sum::<f32>(),
            6.0
        );
        assert!(choke.score > 0.0);
    }

    #[test]
    fn an_alternate_crossing_keeps_the_approaches_connected() {
        let grid = terrain(&[
            ".....###.....",
            ".............",
            ".....###.....",
            ".....###.....",
            ".....###.....",
            ".............",
            ".....###.....",
        ]);
        let chokes = identify(&grid, VEHICLE, &[], LIMITS);
        assert!(!chokes.is_empty());
        assert!(chokes.iter().all(|choke| choke.detour.is_some()));
    }

    #[test]
    fn the_same_crossing_can_be_a_choke_for_vehicles_and_open_ground_for_bots() {
        let grid = terrain(&[
            ".....+++.....",
            ".....+++.....",
            ".....+++.....",
            ".............",
            ".....+++.....",
            ".....+++.....",
            ".....+++.....",
        ]);
        assert!(!identify(&grid, VEHICLE, &[], LIMITS).is_empty());
        assert!(identify(&grid, BOT, &[], LIMITS).is_empty());
    }

    #[test]
    fn open_ground_and_wide_parallel_bypasses_do_not_create_chokes() {
        let open = terrain(&["........."; 9]);
        assert!(identify(&open, VEHICLE, &[], LIMITS).is_empty());
        let bypass = terrain(&[
            ".............",
            ".............",
            ".............",
            ".....###.....",
            ".....###.....",
            ".....###.....",
            ".............",
            ".....###.....",
            ".....###.....",
        ]);
        assert!(identify(&bypass, VEHICLE, &[], LIMITS).is_empty());
    }
}
