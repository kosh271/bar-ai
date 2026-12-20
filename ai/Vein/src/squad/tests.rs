use super::posture::Posture;
use super::*;

/// Orders for a squad that has not met resistance yet.
fn orders(
    units: &[Combatant],
    enemies: &[Combatant],
    raid: Option<Raid>,
    map_size: Point,
    frame: i32,
    passable: impl Fn(&Combatant, Point) -> bool,
) -> Vec<Order> {
    let intent = Intent {
        posture: Posture::Advance,
        rally: map_size,
    };
    super::orders(units, enemies, raid, intent, map_size, frame, passable).0
}

const MAP: Point = Point {
    x: 4_096.0,
    z: 4_096.0,
};

fn point(x: f32, z: f32) -> Point {
    Point { x, z }
}

fn unit(id: i32, x: f32, z: f32, range: f32) -> Combatant {
    Combatant {
        id,
        point: point(x, z),
        range,
        dps: 50.0,
        laser_dps: 0.0,
        visible: true,
        speed: 60.0,
        health: 300.0,
        targetable: true,
    }
}

fn move_point(order: Order) -> Point {
    match order {
        Order::Move { point, .. } => point,
        _ => panic!("expected a move, got {order:?}"),
    }
}

#[test]
fn distant_squad_moves_in_separate_formation_slots_and_waits_for_a_nearby_straggler() {
    let raid = Raid {
        point: point(2_000.0, 1_000.0),
        target: None,
        specific: false,
        approach_from: point(1_000.0, 1_000.0),
        waypoint: None,
    };
    let even = [
        unit(1, 1_000.0, 960.0, 300.0),
        unit(2, 1_000.0, 1_040.0, 300.0),
    ];
    let order = orders(&even, &[], Some(raid), MAP, 0, |_, _| true);
    assert_eq!(move_point(order[0]), point(1_192.0, 964.0));
    assert_eq!(move_point(order[1]), point(1_192.0, 1_036.0));
    let behind = [even[0], unit(2, 850.0, 1_040.0, 300.0)];
    let order = orders(&behind, &[], Some(raid), MAP, 0, |_, _| true);
    assert!(order.into_iter().all(|order| move_point(order).x < 1_000.0));
}

#[test]
fn a_close_raid_splits_into_two_wings_then_both_attack() {
    let raid = Raid {
        point: point(1_000.0, 1_000.0),
        target: Some(40),
        specific: true,
        approach_from: point(700.0, 1_000.0),
        waypoint: None,
    };
    let start = [unit(1, 710.0, 980.0, 250.0), unit(2, 710.0, 1_020.0, 250.0)];
    let order = orders(&start, &[], Some(raid), MAP, 0, |_, _| true);
    assert!(move_point(order[0]).z < 850.0 && move_point(order[1]).z > 1_150.0);
    let arrived = [
        Combatant {
            point: move_point(order[0]),
            ..start[0]
        },
        Combatant {
            point: move_point(order[1]),
            ..start[1]
        },
    ];
    let order = orders(&arrived, &[], Some(raid), MAP, 0, |_, _| true);
    assert_eq!(
        order,
        [
            Order::Attack {
                unit: 1,
                target: 40
            },
            Order::Attack {
                unit: 2,
                target: 40
            }
        ]
    );
    let order = orders(&start, &[], Some(raid), MAP, 0, |_, pos| pos.z >= 950.0);
    assert!(
        order
            .iter()
            .all(|order| matches!(order, Order::Attack { target: 40, .. }))
    );
}

#[test]
fn kiting_fires_in_the_safe_range_band_and_weaves_against_cannon_majority() {
    let attacker = unit(1, 1_360.0, 1_000.0, 420.0);
    let cannon = unit(2, 1_000.0, 1_000.0, 300.0);
    let order = orders(&[attacker], &[cannon], None, MAP, 0, |_, _| true);
    assert_eq!(order, [Order::Attack { unit: 1, target: 2 }]);

    let danger = Combatant {
        point: point(1_275.0, 1_000.0),
        ..attacker
    };
    let run = |enemies: &[Combatant], frame| {
        move_point(orders(&[danger], enemies, None, MAP, frame, |_, _| true)[0])
    };
    let laser = Combatant {
        id: 3,
        laser_dps: 50.0,
        dps: 50.0,
        ..cannon
    };
    let light_laser = Combatant {
        dps: 25.0,
        laser_dps: 25.0,
        ..laser
    };
    assert!(run(&[cannon, light_laser], 0).z > 1_000.0);
    assert!(run(&[cannon, light_laser], 30).z < 1_000.0);
    assert_eq!(run(&[cannon, laser], 0).z, 1_000.0);
}

#[test]
fn flanking_units_can_fire_without_chasing_two_moving_waypoints() {
    let raid = Raid {
        point: point(1000.0, 1000.0),
        target: Some(40),
        specific: true,
        approach_from: point(600.0, 1000.0),
        waypoint: None,
    };
    let force = [unit(1, 825.0, 900.0, 250.0), unit(2, 825.0, 1100.0, 250.0)];
    let orders = orders(&force, &[], Some(raid), MAP, 0, |_, _| true);
    assert_eq!(
        orders,
        [
            Order::Attack {
                unit: 1,
                target: 40
            },
            Order::Attack {
                unit: 2,
                target: 40
            },
        ]
    );
}

#[test]
fn a_prospect_without_a_known_target_kites_a_local_contact() {
    let attacker = unit(1, 1_500.0, 1_000.0, 250.0);
    let enemy = unit(2, 1_750.0, 1_000.0, 300.0);
    let raid = Raid {
        point: enemy.point,
        target: None,
        specific: false,
        approach_from: attacker.point,
        waypoint: None,
    };
    let order = orders(&[attacker], &[enemy], Some(raid), MAP, 0, |_, _| true);
    assert!(move_point(order[0]).x < attacker.point.x);
}

#[test]
fn kiting_holds_the_safe_band_when_a_threat_leaves_sight() {
    let attacker = unit(1, 1_360.0, 1_000.0, 420.0);
    let enemy = Combatant {
        visible: false,
        ..unit(2, 1_000.0, 1_000.0, 300.0)
    };
    let order = orders(&[attacker], &[enemy], None, MAP, 0, |_, _| true);
    assert_eq!(move_point(order[0]), attacker.point);
}

#[test]
fn outranged_scout_goes_around_the_defender_without_entering_range() {
    let scout = unit(1, 500.0, 1000.0, 220.0);
    let defender = unit(2, 940.0, 1000.0, 390.0);
    let raid = Raid {
        point: point(1800.0, 1050.0),
        target: None,
        specific: false,
        approach_from: scout.point,
        waypoint: None,
    };
    let open = |_: &Combatant, _: Point| true;
    let turn = move_point(orders(&[scout], &[defender], Some(raid), MAP, 0, open)[0]);
    assert!(turn.z > scout.point.z);
    assert!(turn.distance(defender.point) > defender.range + RANGE_BUFFER);
    let blocked = |_: &Combatant, p: Point| p.z <= scout.point.z;
    let other = move_point(orders(&[scout], &[defender], Some(raid), MAP, 0, blocked)[0]);
    assert!(other.z < scout.point.z);
    let mut traveler = scout;
    for _ in 0..12 {
        let step = orders(&[traveler], &[defender], Some(raid), MAP, 0, open);
        traveler.point = move_point(step[0]);
        assert!(traveler.point.distance(defender.point) >= defender.range + RANGE_BUFFER);
    }
    assert!(traveler.point.distance(raid.point) < 10.0);
}
