//! Search for factories and clear exits before committing any construction
//! orders. All stored rectangles use world coordinates, including the exit
//! reservations held after a factory finishes.
//!
//! An exit is a short doorway owned by one factory. [`crate::egress`] carries
//! on from its far end with a lane that factories may share.

use crate::egress::{FactoryLanes, Surface};
use crate::native::{DefId, Native, Site};
use crate::strategy::Point;
use crate::terrain::Terrain;
use std::collections::BTreeSet;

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
    /// `None` for aircraft.
    pub surface: Option<Surface>,
}

#[derive(Clone, Copy)]
pub struct Exit {
    /// The doorway in front of the factory.
    pub area: Rect,
    pub width: f32,
    pub rally: Point,
    /// Where the doorway ends and the lane begins.
    pub start: Point,
    pub facing: i32,
    pub factory: DefId,
}

impl Exit {
    /// The facing as a step on the terrain grid.
    pub fn heading(&self) -> (i32, i32) {
        usize::try_from(self.facing)
            .ok()
            .and_then(|facing| FORWARD.get(facing))
            .map_or((0, 0), |forward| (forward.x as i32, forward.z as i32))
    }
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

/// Reserve a doorway twice as wide as the largest product. Test all of it
/// against known obstacles and each unit's terrain requirements. Without a
/// lane, the rally point lies beyond the base area.
#[allow(clippy::too_many_arguments)]
pub fn exit(
    terrain: Option<&Terrain>,
    map: Point,
    factory: DefId,
    site: Site,
    footprint: Rect,
    base: Point,
    movers: &[ExitMovement],
    blockers: &[Rect],
) -> Option<Exit> {
    let forward = *FORWARD.get(usize::try_from(site.facing).ok()?)?;
    // Use the largest footprint in either orientation. The doorway is
    // twice its full width, including enough space for the unit to turn.
    let half_width = movers.iter().map(|mover| mover.width).reduce(f32::max)?;
    let front = if forward.x != 0.0 {
        (footprint.max.x - footprint.min.x) * 0.5
    } else {
        (footprint.max.z - footprint.min.z) * 0.5
    };
    let from_base = (site.point.x - base.x) * forward.x + (site.point.z - base.z) * forward.z;
    let end = front + MIN_EXIT_LENGTH.max(half_width + 48.0);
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
    if movers.iter().any(|mover| mover.surface.is_some()) {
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
                    mover
                        .surface
                        .is_none_or(|surface| surface.passes(terrain, index))
                }) {
                    return None;
                }
            }
        }
    }
    let beyond_base = (BASE_EXIT + half_width - from_base).max(end) - 16.0;
    Some(Exit {
        area,
        width: 2.0 * half_width,
        rally: place(beyond_base, 0.0),
        start: place(end, 0.0),
        facing: site.facing,
        factory,
    })
}

#[derive(Clone, Copy)]
pub struct FactorySearch<'a> {
    pub terrain: Option<&'a Terrain>,
    pub base: Point,
    pub builder: Point,
    pub enemy: Option<Point>,
    /// Existing structures and blocking features.
    pub blockers: &'a [Rect],
    /// Footprints other orders have claimed.
    pub solid: &'a [Rect],
    pub doorways: &'a [Rect],
    pub corridors: &'a [Rect],
    /// This factory type's ways out, if its products need one.
    pub lanes: Option<&'a FactoryLanes>,
}

/// Check one factory site. Its footprint must leave every reservation alone and
/// its doorway may cross other factories' corridors but no other reservation.
/// Given lanes for this type, one must be traceable from the doorway without
/// crossing the factory or claimed ground.
pub fn admit(
    search: &FactorySearch<'_>,
    map: Point,
    def: DefId,
    site: Site,
    footprint: Rect,
    movers: &[ExitMovement],
) -> Option<Exit> {
    let taken = |area: Rect, rects: &[Rect]| rects.iter().any(|&other| area.overlaps(other));
    if taken(footprint, search.solid)
        || taken(footprint, search.doorways)
        || taken(footprint, search.corridors)
    {
        return None;
    }
    let mut door = exit(
        search.terrain,
        map,
        def,
        site,
        footprint,
        search.base,
        movers,
        search.blockers,
    )?;
    if taken(door.area, search.solid) || taken(door.area, search.doorways) {
        return None;
    }
    if let Some((terrain, lanes)) = search.terrain.zip(search.lanes) {
        let lane = lanes.trace(terrain, door.start, door.heading())?;
        let corridor = lane.corridor(terrain, lanes.clearance(), &mut BTreeSet::new());
        // The lane must not wrap round through the factory itself.
        if corridor
            .iter()
            .any(|&rect| rect.overlaps(footprint) || taken(rect, search.solid))
        {
            return None;
        }
        door.rally = lane.rally;
    }
    Some(door)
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
                // Only trace a lane for a site that would win.
                if best.is_some_and(|(old, _, _)| old <= score) || !allowed(site) {
                    continue;
                }
                let Some(clear) = admit(&search, map, def, site, footprint, &movers) else {
                    continue;
                };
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
    use crate::terrain::{Hull, Movement};

    const MAP: Point = Point {
        x: 1024.0,
        z: 1024.0,
    };
    const BASE: Point = Point { x: 400.0, z: 400.0 };
    const LAND: ExitMovement = ExitMovement {
        width: 32.0,
        surface: Some(Surface {
            hull: Hull::Ground,
            movement: Movement {
                max_slope: 0.2,
                max_depth: 12.0,
            },
        }),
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
                1,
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
        assert!(lane.rally.z >= BASE.z + BASE_EXIT);
        let blocker = Rect::around(Point { x: 425.0, z: 610.0 }, 5.0, 10.0);
        assert!(check(south, &[blocker]).is_none());
        assert!(check(north, &[blocker]).is_some());
        let search = FactorySearch {
            terrain: Some(&terrain),
            base: BASE,
            builder: BASE,
            enemy: Some(Point { x: 400.0, z: 800.0 }),
            blockers: &[],
            solid: &[],
            doorways: &[],
            corridors: &[],
            lanes: None,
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
            exit(Some(terrain), MAP, 1, site, footprint, BASE, movers, &[])
        };
        assert!(check(&ground(10.0, Some(39)), &[LAND]).is_none());
        let surface = |hull, max_slope, max_depth| ExitMovement {
            surface: Some(Surface {
                hull,
                movement: Movement {
                    max_slope,
                    max_depth,
                },
            }),
            ..LAND
        };
        let bot = surface(Hull::Ground, 0.7, 12.0);
        assert!(check(&ground(10.0, Some(39)), &[bot]).is_some());
        assert!(check(&ground(10.0, Some(39)), &[bot, LAND]).is_none());
        let ship = surface(Hull::Ship, 0.2, 12.0);
        assert!(check(&ground(-24.0, None), &[ship]).is_some());
        assert!(check(&ground(-6.0, None), &[ship]).is_none());
    }

    #[test]
    fn doorways_stay_private_but_may_cross_a_shared_corridor() {
        let terrain = ground(10.0, None);
        let site = Site {
            point: BASE,
            facing: 0,
        };
        let footprint = Rect::footprint(site, 10, 12);
        let across = [Rect::around(Point { x: 400.0, z: 560.0 }, 200.0, 16.0)];
        let admit_with = |doorways: &[Rect], corridors: &[Rect]| {
            let search = FactorySearch {
                terrain: Some(&terrain),
                base: BASE,
                builder: BASE,
                enemy: None,
                blockers: &[],
                solid: &[],
                doorways,
                corridors,
                lanes: None,
            };
            admit(&search, MAP, 1, site, footprint, &[LAND]).is_some()
        };
        assert!(admit_with(&[], &across));
        assert!(!admit_with(&across, &[]));
        assert!(!admit_with(&[], &[footprint]));
    }
}
