//! Steer a squad around predicted threat on the way to its goal.

use super::Layer;
use super::grid::{Grid, Passage};
use super::predict::Forecast;
use crate::strategy::Point;
use std::cmp::Reverse;
use std::collections::BinaryHeap;

/// Detour only when the straight trip meets pressure above this share of the
/// squad's own firepower, and keep detouring until it falls to half of that.
const TRIGGER: f32 = 0.35;
/// A step costs up to `1 + AVOIDANCE` times a safe one: three times when the
/// pressure equals the squad's firepower, approaching five.
const AVOIDANCE: f32 = 4.0;
/// Grid cells ahead to aim for.
const LOOKAHEAD: usize = 3;

/// A cost field toward one goal, reused until the goal or forecast changes.
pub struct Detour {
    goal: usize,
    version: u32,
    costs: Vec<u32>,
}

/// The squad making the trip.
#[derive(Clone, Copy)]
pub struct Traveller {
    pub layer: Layer,
    /// The squad's total damage per second.
    pub power: f32,
    /// Distance from the goal within which the squad accepts the fight.
    pub engage: f32,
}

/// The next point on a safer route, or `None` to head straight there.
pub fn detour(
    forecast: &Forecast,
    version: u32,
    passage: &Passage,
    squad: Traveller,
    from: Point,
    goal: Point,
    state: &mut Option<Detour>,
) -> Option<Point> {
    let grid = forecast.grid;
    let exposure = forecast.exposure(squad.layer, from, goal, squad.engage);
    let share = if state.is_some() { 0.5 } else { 1.0 };
    if exposure <= share * TRIGGER * squad.power {
        *state = None;
        return None;
    }
    let target = passage.entry(grid, goal)?;
    if state
        .as_ref()
        .is_none_or(|d| d.goal != target || d.version != version)
    {
        *state = Some(Detour {
            goal: target,
            version,
            costs: costs_to(forecast, passage, squad, target),
        });
    }
    let costs = &state.as_ref()?.costs;
    let mut cell = passage.entry(grid, from)?;
    if costs[cell] == u32::MAX {
        return None;
    }
    for _ in 0..LOOKAHEAD {
        let Some((next, _)) = passage
            .neighbors(grid, cell)
            .filter(|&(next, _)| costs[next] < costs[cell])
            .min_by_key(|&(next, _)| costs[next])
        else {
            break;
        };
        cell = next;
    }
    (cell != target).then(|| grid.center(cell))
}

/// Dijkstra outward from the goal, pricing distance by the threat along it.
fn costs_to(forecast: &Forecast, passage: &Passage, squad: Traveller, goal: usize) -> Vec<u32> {
    let grid: Grid = forecast.grid;
    let goal_point = grid.center(goal);
    let weight = |cell: usize| {
        if grid.center(cell).distance(goal_point) <= squad.engage {
            return 1.0;
        }
        let pressure = forecast.cell_pressure(squad.layer, cell);
        1.0 + AVOIDANCE * pressure / (pressure + squad.power.max(1.0))
    };
    let mut costs = vec![u32::MAX; grid.len()];
    costs[goal] = 0;
    let mut queue = BinaryHeap::from([Reverse((0_u32, goal))]);
    while let Some(Reverse((cost, cell))) = queue.pop() {
        if cost != costs[cell] {
            continue;
        }
        // The squad will travel from the neighbor into this cell.
        let entering = weight(cell);
        for (next, step) in passage.neighbors(grid, cell) {
            let total = cost.saturating_add((step * entering) as u32);
            if total < costs[next] {
                costs[next] = total;
                queue.push(Reverse((total, next)));
            }
        }
    }
    costs
}

#[cfg(test)]
mod tests {
    use super::super::Weapon;
    use super::super::predict::{Group, Mover};
    use super::*;

    fn turret_at(point: Point) -> Forecast {
        let grid = Grid::new(
            Point {
                x: 2_048.0,
                z: 2_048.0,
            },
            None,
        );
        let group = Group {
            def: 1,
            count: 1,
            point,
            velocity: Point { x: 0.0, z: 0.0 },
            age: 0.0,
            stationary: true,
        };
        Forecast::build(grid, vec![group], |_| {
            Some(Mover {
                weapons: [Weapon {
                    range: 300.0,
                    dps: 200.0,
                }; 4],
                speed: 0.0,
                passage: None,
            })
        })
    }

    #[test]
    fn a_squad_goes_around_a_turret_but_not_around_nothing() {
        let forecast = turret_at(Point {
            x: 1_024.0,
            z: 1_024.0,
        });
        let passage = Passage::free(forecast.grid);
        let squad = Traveller {
            layer: Layer::Surface,
            power: 100.0,
            engage: 200.0,
        };
        let goal = Point {
            x: 1_800.0,
            z: 1_024.0,
        };
        let mut state = None;
        let mut from = Point {
            x: 200.0,
            z: 1_024.0,
        };
        for _ in 0..20 {
            let Some(next) = detour(&forecast, 1, &passage, squad, from, goal, &mut state) else {
                break;
            };
            assert_eq!(forecast.pressure(Layer::Surface, next), 0.0, "{next:?}");
            from = next;
        }
        // It moved on, to a spot from which the straight trip is acceptable.
        assert!(from.x > 700.0 && from.distance(goal) < 1_200.0, "{from:?}");
        assert!(forecast.exposure(squad.layer, from, goal, squad.engage) <= TRIGGER * squad.power);
        let clear = Point { x: 200.0, z: 64.0 };
        let end = Point {
            x: 1_800.0,
            z: 64.0,
        };
        assert!(detour(&forecast, 1, &passage, squad, clear, end, &mut None).is_none());
    }
}
