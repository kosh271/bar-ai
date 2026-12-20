//! The coarse grid that predictions and detours are computed on, and which of
//! its cells connect for a given way of moving.

use crate::strategy::Point;
use crate::terrain::Terrain;

/// Target cell size in world units, rounded up to whole terrain cells.
const CELL: f32 = 128.0;
const DIAGONAL: f32 = std::f32::consts::SQRT_2;

#[derive(Clone, Copy, Debug)]
pub struct Grid {
    pub columns: usize,
    pub rows: usize,
    pub cell: f32,
}

impl Grid {
    /// Cover the map with cells that are whole multiples of the terrain's.
    pub fn new(map: Point, terrain_square: Option<f32>) -> Self {
        let cell = terrain_square.map_or(CELL, |square| (CELL / square).ceil() * square);
        Self {
            columns: (map.x / cell).ceil().max(1.0) as usize,
            rows: (map.z / cell).ceil().max(1.0) as usize,
            cell,
        }
    }

    pub fn len(&self) -> usize {
        self.columns * self.rows
    }

    pub fn index(&self, point: Point) -> usize {
        let x = ((point.x / self.cell).max(0.0) as usize).min(self.columns - 1);
        let z = ((point.z / self.cell).max(0.0) as usize).min(self.rows - 1);
        z * self.columns + x
    }

    pub fn coordinates(&self, index: usize) -> (usize, usize) {
        (index % self.columns, index / self.columns)
    }

    pub fn center(&self, index: usize) -> Point {
        let (x, z) = self.coordinates(index);
        Point {
            x: (x as f32 + 0.5) * self.cell,
            z: (z as f32 + 0.5) * self.cell,
        }
    }
}

/// Which grid cells a mover can enter and cross between. Edges are recorded so
/// that two usable cells separated by a cliff do not connect.
pub struct Passage {
    open: Vec<bool>,
    /// Can cross from this cell to its neighbor at +X.
    east: Vec<bool>,
    /// Can cross from this cell to its neighbor at +Z.
    south: Vec<bool>,
}

impl Passage {
    /// Unobstructed movement, for aircraft or when no terrain is available.
    pub fn free(grid: Grid) -> Self {
        Self {
            open: vec![true; grid.len()],
            east: vec![true; grid.len()],
            south: vec![true; grid.len()],
        }
    }

    /// A cell is open if any terrain sample in it is, and two cells connect if
    /// usable samples actually face each other across their border. This is
    /// optimistic: an obstacle inside one cell does not separate its two sides.
    pub fn from_terrain(grid: Grid, terrain: &Terrain, usable: impl Fn(usize) -> bool) -> Self {
        let (width, height, square) = terrain.dimensions();
        let per_cell = (grid.cell / square).round().max(1.0) as usize;
        let mut passage = Self {
            open: vec![false; grid.len()],
            east: vec![false; grid.len()],
            south: vec![false; grid.len()],
        };
        let cell_of = |x: usize, z: usize| {
            (z / per_cell).min(grid.rows - 1) * grid.columns + (x / per_cell).min(grid.columns - 1)
        };
        for z in 0..height {
            for x in 0..width {
                if !usable(z * width + x) {
                    continue;
                }
                let cell = cell_of(x, z);
                passage.open[cell] = true;
                if x + 1 < width && cell_of(x + 1, z) != cell && usable(z * width + x + 1) {
                    passage.east[cell] = true;
                }
                if z + 1 < height && cell_of(x, z + 1) != cell && usable((z + 1) * width + x) {
                    passage.south[cell] = true;
                }
            }
        }
        passage
    }

    /// Reachable neighbors with the travel distance to each. A diagonal needs
    /// both ways round the corner to be clear.
    pub fn neighbors(&self, grid: Grid, index: usize) -> impl Iterator<Item = (usize, f32)> {
        let (x, z) = grid.coordinates(index);
        let at = move |x: usize, z: usize| z * grid.columns + x;
        let step_x = move |x: usize, z: usize, dx: isize| {
            let next = x.checked_add_signed(dx).filter(|&n| n < grid.columns)?;
            self.east[at(x.min(next), z)].then_some(next)
        };
        let step_z = move |x: usize, z: usize, dz: isize| {
            let next = z.checked_add_signed(dz).filter(|&n| n < grid.rows)?;
            self.south[at(x, z.min(next))].then_some(next)
        };
        [
            (-1, 0),
            (1, 0),
            (0, -1),
            (0, 1),
            (-1, -1),
            (1, -1),
            (-1, 1),
            (1, 1),
        ]
        .into_iter()
        .filter_map(move |(dx, dz)| {
            if dz == 0 {
                Some((at(step_x(x, z, dx)?, z), grid.cell))
            } else if dx == 0 {
                Some((at(x, step_z(x, z, dz)?), grid.cell))
            } else {
                let nx = step_x(x, z, dx)?;
                let nz = step_z(x, z, dz)?;
                (step_z(nx, z, dz).is_some() && step_x(x, nz, dx).is_some())
                    .then_some((at(nx, nz), grid.cell * DIAGONAL))
            }
        })
    }

    /// The cell at `point`, or an open one beside it.
    pub fn entry(&self, grid: Grid, point: Point) -> Option<usize> {
        let index = grid.index(point);
        if self.open[index] {
            return Some(index);
        }
        let (x, z) = grid.coordinates(index);
        (z.saturating_sub(1)..=(z + 1).min(grid.rows - 1))
            .flat_map(|z| {
                (x.saturating_sub(1)..=(x + 1).min(grid.columns - 1))
                    .map(move |x| z * grid.columns + x)
            })
            .filter(|&cell| self.open[cell])
            .min_by(|&a, &b| {
                grid.center(a)
                    .distance(point)
                    .total_cmp(&grid.center(b).distance(point))
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_wall_disconnects_cells_except_at_its_gap() {
        // 32 x 32 terrain cells of 16 units make a 4 x 4 grid of 128.
        let mut slopes = vec![0.0; 32 * 32];
        for z in 0..24 {
            slopes[z * 32 + 15] = 1.0;
            slopes[z * 32 + 16] = 1.0;
        }
        let terrain = Terrain::from_recoil(64, 64, &[10.0; 4096], &slopes).unwrap();
        let grid = Grid::new(Point { x: 512.0, z: 512.0 }, Some(16.0));
        let passage = Passage::from_terrain(grid, &terrain, |i| slopes[i] < 0.5);
        let crosses = |z: usize| {
            passage
                .neighbors(grid, z * grid.columns + 1)
                .any(|(next, _)| next == z * grid.columns + 2)
        };
        assert!(!crosses(0));
        assert!(crosses(3));
    }
}
