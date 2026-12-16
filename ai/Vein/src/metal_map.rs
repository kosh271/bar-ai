//! Choose representative extractor sites on maps without discrete metal spots.
//!
//! Recoil's general spot finder can return thousands of adjacent sites on a
//! metal carpet. Feeding all of them to the cluster planner can fill the
//! entire opening queue before the first factory. Sample the full map once,
//! then use the same small set for construction, scouting and path analysis.

use crate::strategy::{Deposit, Point};

/// Recoil stores the metal grid in row-major order, with 16 world units
/// between samples. `scale` combines map richness and T1 extraction depth.
///
/// Divide the map into at most 40 by 40 tiles. For each tile take the best
/// of its center and four inner corners. Even adjacent corner candidates
/// stay one extractor diameter apart. Uniform patches prefer the center.
/// Each metal cell contributes to at most five sums, independent of radius.
pub fn sample(grid: &[i16], width: usize, radius: f32, scale: f32) -> Vec<Deposit> {
    const CELL: f32 = 16.0;
    if width == 0
        || grid.len() % width != 0
        || !radius.is_finite()
        || radius <= 0.0
        || !scale.is_finite()
        || scale <= 0.0
    {
        return Vec::new();
    }
    let height = grid.len() / width;
    let r = (radius / CELL).ceil() as usize;
    let step = 20
        .max(width.max(height).div_ceil(40))
        .max(4 * r.min(width.max(height)));
    let mut spots = Vec::new();
    for z in (0..height).step_by(step) {
        for x in (0..width).step_by(step) {
            let mut best = None;
            for (dx, dz) in [(2, 2), (1, 1), (3, 1), (1, 3), (3, 3)] {
                let cx = x + dx * step / 4;
                let cz = z + dz * step / 4;
                if cx >= width || cz >= height {
                    continue;
                }
                let mut sum = 0.0;
                for row in cz.saturating_sub(r)..cz.saturating_add(r).min(height) {
                    for col in cx.saturating_sub(r)..cx.saturating_add(r).min(width) {
                        let x = (col as f32 + 0.5 - cx as f32) * CELL;
                        let z = (row as f32 + 0.5 - cz as f32) * CELL;
                        if x * x + z * z < radius * radius {
                            sum += f32::from(grid[row * width + col].max(0));
                        }
                    }
                }
                let income = sum * scale;
                if income > 0.0 && best.is_none_or(|spot: Deposit| income > spot.income) {
                    let point = Point {
                        x: cx as f32 * CELL,
                        z: cz as f32 * CELL,
                    };
                    best = Some(Deposit { point, income });
                }
            }
            spots.extend(best);
        }
    }
    spots
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn uniform_metal_is_sampled_across_both_axes_with_finite_opening_clusters() {
        let spots = sample(&vec![1; 800 * 800], 800, 24.0, 0.5);
        assert_eq!(spots.len(), 40 * 40);
        assert_eq!(spots[0].point, Point { x: 160.0, z: 160.0 });
        assert_eq!(spots[0].income, 2.0);
        assert_eq!(
            spots.last().unwrap().point,
            Point {
                x: 12640.0,
                z: 12640.0
            }
        );
    }

    #[test]
    fn sample_uses_nearby_rich_patch_and_skips_barren_cells() {
        let mut grid = vec![0; 40 * 20];
        grid[4 * 40 + 4] = 12;
        grid[9 * 40 + 9] = 1;
        let spots = sample(&grid, 40, 24.0, 0.25);
        assert_eq!(spots.len(), 1);
        assert_eq!(spots[0].income, 3.0);
        assert_eq!(spots[0].point, Point { x: 80.0, z: 80.0 });
        assert!(sample(&[0; 16], 4, 24.0, 1.0).is_empty());
        assert!(sample(&[1; 15], 4, 24.0, 1.0).is_empty());
    }
}
