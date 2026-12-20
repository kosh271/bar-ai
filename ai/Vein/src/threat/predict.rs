//! Mark every cell each enemy group could reach within the horizon, weighted
//! toward its heading and toward sooner arrival, then pad by weapon range.
//! The result is what *could* arrive, summed over groups, not an expected
//! value.

use super::contacts::Track;
use super::grid::{Grid, Passage};
use super::{Layer, Weapon};
use crate::native::DefId;
use crate::strategy::Point;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BinaryHeap};

/// How far ahead to forecast, in seconds.
const HORIZON: f32 = 45.0;
/// Arrivals this soon count in full.
const IMMINENT: f32 = 15.0;
/// Weight of an arrival at the edge of the horizon.
const FAR_WEIGHT: f32 = 0.2;
/// Seconds for an old sighting to lose half its weight.
const HALF_LIFE: f32 = 20.0;
/// Sightings faded below this weight are no longer projected, only given their
/// weapon reach around where they were last seen.
const MIN_CONFIDENCE: f32 = 0.25;
/// Share of the travel distance allowed to a unit seen standing still, which
/// has shown no intention of going anywhere.
const IDLE_REACH: f32 = 0.3;
/// Weight kept directly behind a unit at full speed.
const REARWARD: f32 = 0.25;
/// Cells this close to the start take their bearing straight from the unit's
/// heading. Farther ones inherit the bearing of the route leading to them, so
/// a path that bends round terrain keeps its weight.
const LEAD: usize = 2;
/// Longest projected travel, which also bounds the cost of fast aircraft.
const MAX_REACH: f32 = 4_000.0;
/// Groups beyond this many are not projected, only given their weapon reach.
const MAX_FLOWS: usize = 64;

/// Units of one type, in one cell, heading the same way.
#[derive(Clone, Copy, Debug)]
pub struct Group {
    pub def: DefId,
    pub count: u32,
    pub point: Point,
    pub velocity: Point,
    /// Seconds since the newest sighting.
    pub age: f32,
    pub stationary: bool,
}

/// What the forecast needs to know about a group's type.
pub struct Mover<'a> {
    pub weapons: [Weapon; 4],
    pub speed: f32,
    /// Where it can travel. `None` means straight lines, as for aircraft.
    pub passage: Option<&'a Passage>,
}

/// Merge sightings so that fifty identical units cost one projection.
pub fn group<'a>(
    tracks: impl Iterator<Item = &'a Track>,
    grid: Grid,
    frame: i32,
    speed_of: impl Fn(DefId) -> f32,
) -> Vec<Group> {
    let mut groups = BTreeMap::new();
    for track in tracks {
        let pace = track.velocity.x.hypot(track.velocity.z);
        // One of eight compass sectors, or none when barely moving.
        let heading = (pace >= 0.15 * speed_of(track.def) && pace > 0.0).then(|| {
            let turn = track.velocity.z.atan2(track.velocity.x) / std::f32::consts::TAU;
            (turn * 8.0).round().rem_euclid(8.0) as u8
        });
        let age = (frame - track.seen).max(0) as f32 / 30.0;
        let group = groups
            .entry((track.def, grid.index(track.point), heading))
            .or_insert(Group {
                def: track.def,
                count: 0,
                point: Point { x: 0.0, z: 0.0 },
                velocity: Point { x: 0.0, z: 0.0 },
                age,
                stationary: track.stationary,
            });
        group.count += 1;
        group.age = group.age.min(age);
        let share = 1.0 / group.count as f32;
        for (mean, value) in [
            (&mut group.point, track.point),
            (&mut group.velocity, track.velocity),
        ] {
            mean.x += (value.x - mean.x) * share;
            mean.z += (value.z - mean.z) * share;
        }
    }
    groups.into_values().collect()
}

/// Weight (0 to 1) of a group's threat in each cell of a box around it.
struct Footprint {
    x: usize,
    z: usize,
    width: usize,
    weights: Vec<f32>,
}

impl Footprint {
    /// An empty box of `reach` cells around the start, clipped to the map.
    fn around(grid: Grid, start: usize, reach: usize) -> Self {
        let (cx, cz) = grid.coordinates(start);
        let x = cx.saturating_sub(reach);
        let z = cz.saturating_sub(reach);
        let width = (cx + reach).min(grid.columns - 1) - x + 1;
        let height = (cz + reach).min(grid.rows - 1) - z + 1;
        Self {
            x,
            z,
            width,
            weights: vec![0.0; width * height],
        }
    }

    fn height(&self) -> usize {
        self.weights.len() / self.width
    }

    /// Where a map cell inside the box is stored.
    fn local(&self, grid: Grid, cell: usize) -> usize {
        let (x, z) = grid.coordinates(cell);
        (z - self.z) * self.width + x - self.x
    }

    fn set(&mut self, grid: Grid, cell: usize, weight: f32) {
        let local = self.local(grid, cell);
        self.weights[local] = weight;
    }

    /// Pad by a weapon's reach: enlarge the box and spread the weights over
    /// it, using a square with the same area as the weapon circle.
    fn spread(&self, grid: Grid, radius: usize) -> Self {
        let x = self.x.saturating_sub(radius);
        let z = self.z.saturating_sub(radius);
        let width = (self.x + self.width + radius).min(grid.columns) - x;
        let height = (self.z + self.height() + radius).min(grid.rows) - z;
        let mut padded = Self {
            x,
            z,
            width,
            weights: vec![0.0; width * height],
        };
        for row in 0..self.height() {
            let from = row * self.width;
            let to = (self.z - z + row) * width + self.x - x;
            padded.weights[to..to + self.width]
                .copy_from_slice(&self.weights[from..from + self.width]);
        }
        padded.weights = padded.dilated(radius);
        padded
    }

    /// Spread each value over a square of `radius` cells, keeping the maximum.
    fn dilated(&self, radius: usize) -> Vec<f32> {
        let (width, height) = (self.width, self.height());
        let mut rows = vec![0.0_f32; self.weights.len()];
        let mut result = vec![0.0_f32; self.weights.len()];
        for z in 0..height {
            for x in 0..width {
                let span = x.saturating_sub(radius)..=(x + radius).min(width - 1);
                rows[z * width + x] =
                    span.fold(0.0, |best, i| best.max(self.weights[z * width + i]));
            }
        }
        for z in 0..height {
            for x in 0..width {
                let span = z.saturating_sub(radius)..=(z + radius).min(height - 1);
                result[z * width + x] = span.fold(0.0, |best, i| best.max(rows[i * width + x]));
            }
        }
        result
    }
}

/// Weight for reaching a cell `time` seconds after a sighting that is now `age`
/// seconds old: full if within `IMMINENT` from now, falling to `FAR_WEIGHT`.
fn arrival(time: f32, age: f32) -> f32 {
    let ahead = (time - age).max(0.0);
    let fade = ((ahead - IMMINENT) / (HORIZON - IMMINENT)).clamp(0.0, 1.0);
    1.0 - (1.0 - FAR_WEIGHT) * fade
}

/// Favor cells ahead of a moving unit. `align` is the cosine between its
/// heading and the way to the cell, and `pace` its share of top speed.
fn bearing(align: f32, pace: f32) -> f32 {
    let forward = REARWARD + (1.0 - REARWARD) * (0.5 * (1.0 + align)).powi(2);
    1.0 + (forward - 1.0) * pace
}

fn alignment(group: &Group, to: Point) -> f32 {
    let length = group.velocity.x.hypot(group.velocity.z) * group.point.distance(to);
    if length <= 0.0 {
        return 1.0;
    }
    let dot = group.velocity.x * (to.x - group.point.x) + group.velocity.z * (to.z - group.point.z);
    (dot / length).clamp(-1.0, 1.0)
}

/// Where a mobile group could be, by straight lines or along its passage.
fn presence(group: &Group, speed: f32, passage: Option<&Passage>, grid: Grid) -> Option<Footprint> {
    let pace = (group.velocity.x.hypot(group.velocity.z) / speed).clamp(0.0, 1.0);
    let willing = IDLE_REACH + (1.0 - IDLE_REACH) * pace;
    let budget = (speed * (group.age + HORIZON) * willing).min(MAX_REACH);
    let reach = (budget / grid.cell).ceil() as usize;
    let confidence = 0.5_f32.powf(group.age / HALF_LIFE);
    let weigh = |distance: f32, align: f32| {
        confidence * arrival(distance / speed, group.age) * bearing(align, pace)
    };
    let Some(passage) = passage else {
        let mut footprint = Footprint::around(grid, grid.index(group.point), reach);
        for row in 0..footprint.height() {
            for column in 0..footprint.width {
                let cell = (footprint.z + row) * grid.columns + footprint.x + column;
                let center = grid.center(cell);
                let distance = group.point.distance(center);
                if distance <= budget {
                    footprint.set(grid, cell, weigh(distance, alignment(group, center)));
                }
            }
        }
        return Some(footprint);
    };

    let start = passage.entry(grid, group.point)?;
    let mut footprint = Footprint::around(grid, start, reach);
    let (sx, sz) = grid.coordinates(start);
    // Distances are kept in whole world units for the priority queue. Every
    // cell within the budget lies inside the footprint's box.
    let mut best = vec![u32::MAX; footprint.weights.len()];
    best[footprint.local(grid, start)] = 0;
    let mut queue = BinaryHeap::from([Reverse((0_u32, start, 1.0_f32.to_bits()))]);
    while let Some(Reverse((cost, cell, align))) = queue.pop() {
        if best[footprint.local(grid, cell)] != cost {
            continue;
        }
        let align = f32::from_bits(align);
        footprint.set(grid, cell, weigh(cost as f32, align));
        for (next, step) in passage.neighbors(grid, cell) {
            let total = cost + step as u32;
            if total as f32 > budget {
                continue;
            }
            let local = footprint.local(grid, next);
            if best[local] <= total {
                continue;
            }
            let (x, z) = grid.coordinates(next);
            let near = x.abs_diff(sx).max(z.abs_diff(sz)) <= LEAD;
            let next_align = if near {
                alignment(group, grid.center(next))
            } else {
                align
            };
            best[local] = total;
            queue.push(Reverse((total, next, next_align.to_bits())));
        }
    }
    Some(footprint)
}

/// Predicted enemy damage per second that could be brought to bear on each
/// cell, separately for each kind of target.
pub struct Forecast {
    pub grid: Grid,
    pressure: [Vec<f32>; 4],
}

impl Forecast {
    pub fn empty(grid: Grid) -> Self {
        Self {
            grid,
            pressure: std::array::from_fn(|_| vec![0.0; grid.len()]),
        }
    }

    pub fn build<'a>(
        grid: Grid,
        mut groups: Vec<Group>,
        mover: impl Fn(DefId) -> Option<Mover<'a>>,
    ) -> Self {
        let mut forecast = Self::empty(grid);
        // Spend the projection budget on the groups that matter most.
        let weight = |group: &Group| {
            mover(group.def).map_or(0.0, |mover| {
                let dps = mover.weapons.iter().map(|w| w.dps).fold(0.0, f32::max);
                group.count as f32 * dps * 0.5_f32.powf(group.age / HALF_LIFE)
            })
        };
        groups.sort_by(|a, b| weight(b).total_cmp(&weight(a)));
        let mut flows = 0;
        for group in &groups {
            let Some(mover) = mover(group.def) else {
                continue;
            };
            let fresh = 0.5_f32.powf(group.age / HALF_LIFE) >= MIN_CONFIDENCE;
            let project = fresh && !group.stationary && mover.speed > 0.0 && flows < MAX_FLOWS;
            flows += usize::from(project);
            let footprint = project
                .then(|| presence(group, mover.speed, mover.passage, grid))
                .flatten();
            // Weapons of the same reach share one padded footprint.
            let mut spreads: Vec<(usize, Footprint)> = Vec::new();
            for layer in Layer::ALL {
                let weapon = mover.weapons[layer as usize];
                if weapon.dps <= 0.0 {
                    continue;
                }
                let dps = group.count as f32 * weapon.dps;
                let Some(footprint) = &footprint else {
                    forecast.add_disk(layer, group, weapon.range, dps);
                    continue;
                };
                // Half the side, in cells, of a square with the weapon
                // circle's area. 0.886 is half the square root of pi.
                let radius = (0.886 * weapon.range / grid.cell).round() as usize;
                if spreads.iter().all(|&(other, _)| other != radius) {
                    spreads.push((radius, footprint.spread(grid, radius)));
                }
                if let Some((_, spread)) = spreads.iter().find(|&&(other, _)| other == radius) {
                    forecast.add(layer, spread, dps);
                }
            }
        }
        forecast
    }

    fn add(&mut self, layer: Layer, footprint: &Footprint, dps: f32) {
        let pressure = &mut self.pressure[layer as usize];
        for (i, &weight) in footprint.weights.iter().enumerate() {
            let x = footprint.x + i % footprint.width;
            let z = footprint.z + i / footprint.width;
            pressure[z * self.grid.columns + x] += dps * weight;
        }
    }

    /// An exact circle, for turrets and for groups that are not projected.
    fn add_disk(&mut self, layer: Layer, group: &Group, range: f32, dps: f32) {
        let confidence = if group.stationary {
            1.0
        } else {
            0.5_f32.powf(group.age / HALF_LIFE)
        };
        let grid = self.grid;
        let reach = (range / grid.cell).ceil() as usize + 1;
        let (cx, cz) = grid.coordinates(grid.index(group.point));
        for z in cz.saturating_sub(reach)..=(cz + reach).min(grid.rows - 1) {
            for x in cx.saturating_sub(reach)..=(cx + reach).min(grid.columns - 1) {
                let cell = z * grid.columns + x;
                if grid.center(cell).distance(group.point) <= range + 0.5 * grid.cell {
                    self.pressure[layer as usize][cell] += dps * confidence;
                }
            }
        }
    }

    pub fn pressure(&self, layer: Layer, point: Point) -> f32 {
        self.pressure[layer as usize][self.grid.index(point)]
    }

    pub fn cell_pressure(&self, layer: Layer, cell: usize) -> f32 {
        self.pressure[layer as usize][cell]
    }

    /// The worst pressure on a straight trip, ignoring the last `near_goal`
    /// world units of distance, where the squad means to fight anyway.
    pub fn exposure(&self, layer: Layer, from: Point, to: Point, near_goal: f32) -> f32 {
        let span = from.distance(to);
        let samples = (span / self.grid.cell).ceil() as usize;
        (0..=samples)
            .map(|i| {
                let t = i as f32 / samples.max(1) as f32;
                Point {
                    x: from.x + (to.x - from.x) * t,
                    z: from.z + (to.z - from.z) * t,
                }
            })
            .filter(|point| point.distance(to) > near_goal)
            .map(|point| self.pressure(layer, point))
            .fold(0.0, f32::max)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::terrain::Terrain;

    const MAP: Point = Point {
        x: 2_048.0,
        z: 2_048.0,
    };

    fn grid() -> Grid {
        Grid::new(MAP, Some(16.0))
    }

    fn scout(x: f32, z: f32, vx: f32) -> Track {
        Track {
            def: 1,
            point: Point { x, z },
            velocity: Point { x: vx, z: 0.0 },
            seen: 0,
            stationary: false,
        }
    }

    fn mover(passage: Option<&Passage>, surface_dps: f32) -> Mover<'_> {
        let mut weapons = [Weapon::default(); 4];
        weapons[Layer::Surface as usize] = Weapon {
            range: 128.0,
            dps: surface_dps,
        };
        Mover {
            weapons,
            speed: 40.0,
            passage,
        }
    }

    fn forecast(tracks: &[Track], passage: Option<&Passage>) -> Forecast {
        let groups = group(tracks.iter(), grid(), 0, |_| 40.0);
        Forecast::build(grid(), groups, |_| Some(mover(passage, 10.0)))
    }

    fn at(forecast: &Forecast, x: f32, z: f32) -> f32 {
        forecast.pressure(Layer::Surface, Point { x, z })
    }

    #[test]
    fn threat_leads_ahead_of_a_moving_unit_and_counts_every_unit() {
        let one = forecast(&[scout(1_024.0, 1_024.0, 40.0)], None);
        assert!(at(&one, 1_800.0, 1_024.0) > at(&one, 250.0, 1_024.0));
        assert_eq!(
            one.pressure(
                Layer::Air,
                Point {
                    x: 1_024.0,
                    z: 1_024.0
                }
            ),
            0.0
        );
        let three = forecast(&[scout(1_024.0, 1_024.0, 40.0); 3], None);
        let tripled = 3.0 * at(&one, 1_500.0, 1_024.0);
        assert!((at(&three, 1_500.0, 1_024.0) - tripled).abs() < 0.01);
    }

    #[test]
    fn threat_flows_around_a_cliff_instead_of_over_it() {
        // A wall of steep cells at x = 1024 with no gap.
        let mut slopes = vec![0.0; 128 * 128];
        for z in 0..128 {
            slopes[z * 128 + 63] = 1.0;
            slopes[z * 128 + 64] = 1.0;
        }
        let terrain = Terrain::from_recoil(256, 256, &vec![10.0; 65_536], &slopes).unwrap();
        let walker = Passage::from_terrain(grid(), &terrain, |i| slopes[i] < 0.5);
        let blocked = forecast(&[scout(700.0, 1_024.0, 40.0)], Some(&walker));
        let flying = forecast(&[scout(700.0, 1_024.0, 40.0)], None);
        assert_eq!(at(&blocked, 1_700.0, 1_024.0), 0.0);
        assert!(at(&flying, 1_700.0, 1_024.0) > 0.0);
    }
}
