//! Search for factories and clear exits before committing any construction
//! orders. All stored rectangles use world coordinates, including the exit
//! reservations held after a factory finishes.

use crate::native::{DefId, Native, Site};
use crate::strategy::Point;
use crate::terrain::{Movement, Terrain};

const BASE_EXIT: f32 = 352.0;
const MIN_EXIT_LENGTH: f32 = 192.0;
pub const FACTORY_RANGE: f32 = 960.0;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect {
    pub min: Point,
    pub max: Point,
}

impl Rect {
    /// Convert a Recoil footprint in eight-unit map squares to world coordinates.
    /// East and west facings exchange width and depth.
    pub fn footprint(site: Site, mut x: i32, mut z: i32) -> Self {
        if site.facing % 2 != 0 {
            std::mem::swap(&mut x, &mut z);
        }
        Self::around(site.point, x.max(1) as f32 * 4.0, z.max(1) as f32 * 4.0)
    }

    pub fn around(point: Point, x: f32, z: f32) -> Self {
        Self {
            min: Point {
                x: point.x - x,
                z: point.z - z,
            },
            max: Point {
                x: point.x + x,
                z: point.z + z,
            },
        }
    }

    /// Allow touching edges. A positive area of intersection blocks the site.
    pub fn overlaps(self, other: Self) -> bool {
        self.min.x < other.max.x
            && self.max.x > other.min.x
            && self.min.z < other.max.z
            && self.max.z > other.min.z
    }
}

#[derive(Clone, Copy)]
pub struct ExitMovement {
    pub width: f32,
    pub terrain: Option<Movement>,
    pub ship: bool,
}

#[derive(Clone, Copy)]
pub struct Exit {
    pub area: Rect,
    pub width: f32,
    pub rally: Point,
}

const FORWARD: [Point; 4] = [
    Point { x: 0.0, z: 1.0 },
    Point { x: 1.0, z: 0.0 },
    Point { x: 0.0, z: -1.0 },
    Point { x: -1.0, z: 0.0 },
];

fn alignment(from: Point, towards: Point, forward: Point) -> f32 {
    let distance = from.distance(towards).max(1.0);
    ((towards.x - from.x) * forward.x + (towards.z - from.z) * forward.z) / distance
}

/// Reserve a lane twice as wide as the largest product. Test the entire corridor
/// against known obstacles and each unit's terrain requirements. The returned
/// rally point lies beyond the reserved base area.
pub fn exit(
    terrain: Option<&Terrain>,
    map: Point,
    site: Site,
    footprint: Rect,
    base: Point,
    movers: &[ExitMovement],
    blockers: &[Rect],
) -> Option<Exit> {
    let forward = *FORWARD.get(usize::try_from(site.facing).ok()?)?;
    // Use the largest footprint in either orientation. The corridor is
    // twice its full width, including enough space for the unit to turn.
    let half_width = movers.iter().map(|mover| mover.width).reduce(f32::max)?;
    let front = if forward.x != 0.0 {
        (footprint.max.x - footprint.min.x) * 0.5
    } else {
        (footprint.max.z - footprint.min.z) * 0.5
    };
    let from_base = (site.point.x - base.x) * forward.x + (site.point.z - base.z) * forward.z;
    let end = (front + MIN_EXIT_LENGTH).max(BASE_EXIT + half_width - from_base);
    let place = |along, across| Point {
        x: site.point.x + along * forward.x + across * forward.z,
        z: site.point.z + along * forward.z + across * forward.x,
    };
    let a = place(front, -half_width);
    let b = place(end, half_width);
    let area = Rect {
        min: Point {
            x: a.x.min(b.x),
            z: a.z.min(b.z),
        },
        max: Point {
            x: a.x.max(b.x),
            z: a.z.max(b.z),
        },
    };
    if !area.min.on_map(map)
        || !area.max.on_map(map)
        || blockers.iter().any(|&blocker| area.overlaps(blocker))
    {
        return None;
    }
    if movers.iter().any(|mover| mover.terrain.is_some()) {
        let terrain = terrain?;
        let (columns, rows, square) = terrain.dimensions();
        let min_x = (area.min.x / square).floor() as usize;
        let min_z = (area.min.z / square).floor() as usize;
        let max_x = (area.max.x / square).ceil() as usize;
        let max_z = (area.max.z / square).ceil() as usize;
        if max_x > columns || max_z > rows {
            return None;
        }
        for z in min_z..max_z {
            for x in min_x..max_x {
                let index = z * columns + x;
                if !movers.iter().all(|mover| {
                    mover.terrain.is_none_or(|movement| {
                        if mover.ship {
                            terrain.water_at_least(index, movement.max_depth)
                        } else {
                            terrain.passable(index, movement)
                        }
                    })
                }) {
                    return None;
                }
            }
        }
    }
    Some(Exit {
        area,
        width: 2.0 * half_width,
        rally: place(end - 16.0, 0.0),
    })
}

pub struct FactorySearch<'a> {
    pub terrain: Option<&'a Terrain>,
    pub base: Point,
    pub builder: Point,
    pub enemy: Option<Point>,
    pub blockers: &'a [Rect],
    pub reserved: &'a [Rect],
}

/// Search outward from home. Reject blocked exits before ranking travel cost and
/// alignment with the enemy. The caller supplies additional reservation and retry
/// rules through the allowed closure.
pub fn factory_site(
    ai: &Native,
    def: DefId,
    search: FactorySearch<'_>,
    allowed: impl Fn(Site) -> bool,
) -> Option<(Site, Exit)> {
    let map = ai.map_size();
    let movers = ai.factory_movers(def);
    let mut best: Option<(f32, Site, Exit)> = None;
    let mut visited = std::collections::BTreeSet::new();
    // Probe neighborhoods rather than asking for the same closest site for
    // each facing. A site can fit the factory while its front is obstructed.
    for ring in [0.0, 112.0, 224.0, 368.0, 544.0, 736.0, 896.0] {
        let probes = if ring == 0.0 {
            1
        } else if ring < 368.0 {
            8
        } else {
            16
        };
        for i in 0..probes {
            let angle = std::f32::consts::TAU * i as f32 / probes as f32;
            let origin = Point {
                x: search.base.x + angle.cos() * ring,
                z: search.base.z + angle.sin() * ring,
            };
            if !origin.on_map(map) {
                continue;
            }
            for facing in 0..4 {
                let Some(site) = ai.site_facing(def, origin, 84.0, 2, facing) else {
                    continue;
                };
                if !visited.insert((site.point.x as i32, site.point.z as i32, facing)) {
                    continue;
                }
                let score = grouped_score(site, &search);
                let footprint = ai.footprint(def, site);
                if best.is_some_and(|(old, _, _)| old <= score)
                    || !allowed(site)
                    || search.reserved.iter().any(|&area| footprint.overlaps(area))
                {
                    continue;
                }
                let Some(clear) = exit(
                    search.terrain,
                    map,
                    site,
                    footprint,
                    search.base,
                    &movers,
                    search.blockers,
                ) else {
                    continue;
                };
                if search
                    .reserved
                    .iter()
                    .any(|&area| clear.area.overlaps(area))
                {
                    continue;
                }
                best = Some((score, site, clear));
            }
        }
        if best.is_some_and(|(score, _, _)| score < (ring - 90.0) * 0.75) {
            break;
        }
    }
    best.map(|(_, site, route)| (site, route))
}

fn grouped_score(site: Site, search: &FactorySearch<'_>) -> f32 {
    let misalignment = search.enemy.map_or(0.0, |enemy| {
        1.0 - alignment(site.point, enemy, FORWARD[site.facing as usize])
    });
    0.75 * site.point.distance(search.base)
        + 0.25 * site.point.distance(search.builder)
        + 240.0 * misalignment
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAP: Point = Point {
        x: 1024.0,
        z: 1024.0,
    };
    const BASE: Point = Point { x: 400.0, z: 400.0 };
    const LAND: ExitMovement = ExitMovement {
        width: 32.0,
        terrain: Some(Movement {
            max_slope: 0.2,
            max_depth: 12.0,
        }),
        ship: false,
    };

    fn ground(elevation: f32, ridge_z: Option<usize>) -> Terrain {
        let mut slopes = vec![0.0; 64 * 64];
        if let Some(z) = ridge_z {
            slopes[z * 64..(z + 1) * 64].fill(0.6);
        }
        Terrain::from_recoil(128, 128, &vec![elevation; 128 * 128], &slopes).unwrap()
    }

    #[test]
    fn exit_reserves_twice_the_footprint_and_rejects_an_obstructed_preferred_facing() {
        let terrain = ground(10.0, None);
        let south = Site {
            point: BASE,
            facing: 0,
        };
        let north = Site {
            point: BASE,
            facing: 2,
        };
        let check = |site, blockers: &[Rect]| {
            exit(
                Some(&terrain),
                MAP,
                site,
                Rect::footprint(site, 10, 12),
                BASE,
                &[LAND],
                blockers,
            )
        };
        let lane = check(south, &[]).unwrap();
        assert_eq!(lane.width, 64.0);
        assert_eq!(lane.area.max.x - lane.area.min.x, 64.0);
        assert!(lane.rally.z > BASE.z + BASE_EXIT);
        let blocker = Rect::around(Point { x: 425.0, z: 610.0 }, 5.0, 10.0);
        assert!(check(south, &[blocker]).is_none());
        assert!(check(north, &[blocker]).is_some());
        let search = FactorySearch {
            terrain: Some(&terrain),
            base: BASE,
            builder: BASE,
            enemy: Some(Point { x: 400.0, z: 800.0 }),
            blockers: &[],
            reserved: &[],
        };
        assert!(grouped_score(south, &search) < grouped_score(north, &search));
    }

    #[test]
    fn exit_checks_the_movers_terrain_and_ships_need_depth() {
        let site = Site {
            point: BASE,
            facing: 0,
        };
        let footprint = Rect::footprint(site, 10, 12);
        let check = |terrain: &Terrain, movers: &[ExitMovement]| {
            exit(Some(terrain), MAP, site, footprint, BASE, movers, &[])
        };
        assert!(check(&ground(10.0, Some(39)), &[LAND]).is_none());
        let bot = ExitMovement {
            terrain: Some(Movement {
                max_slope: 0.7,
                max_depth: 12.0,
            }),
            ..LAND
        };
        assert!(check(&ground(10.0, Some(39)), &[bot]).is_some());
        assert!(check(&ground(10.0, Some(39)), &[bot, LAND]).is_none());
        let ship = ExitMovement { ship: true, ..LAND };
        assert!(check(&ground(-24.0, None), &[ship]).is_some());
        assert!(check(&ground(-6.0, None), &[ship]).is_none());
    }
}
