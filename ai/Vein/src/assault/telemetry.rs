//! Trace snapshots of what the army believes and intends, for the viewer.

use super::{Assault, REMEMBER_FOR, REMEMBER_MOBILE_FOR, REMEMBER_TURRET_FOR};
use crate::native::Native;
use crate::squad::SquadMode;
use crate::trace::Tracer;
use serde_json::{Value, json};

impl Assault {
    /// Snapshot remembered and visible combat threats for the 1 Hz trace frame.
    pub fn snapshot_threats(&self, ai: &Native) -> Vec<Value> {
        self.threats
            .values()
            .map(|threat| {
                let limit = if threat.stationary {
                    REMEMBER_TURRET_FOR
                } else {
                    REMEMBER_MOBILE_FOR
                };
                let unit = threat.contact.unit;
                json!({
                    "id": unit.id,
                    "def": ai.name(unit.def),
                    "x": unit.point.x,
                    "z": unit.point.z,
                    "range": threat.contact.profile.range,
                    "dps": threat.contact.profile.dps,
                    "laser_dps": threat.contact.profile.laser_dps,
                    "airborne": threat.contact.airborne,
                    "stationary": threat.stationary,
                    "seen": threat.seen,
                    "expires_at": threat.seen + limit,
                })
            })
            .collect()
    }

    /// Snapshot remembered enemy economic targets for the 1 Hz trace frame.
    pub fn snapshot_economy(&self, ai: &Native) -> Vec<Value> {
        self.economy
            .values()
            .map(|entry| {
                json!({
                    "id": entry.asset.unit,
                    "def": ai.name(entry.def),
                    "x": entry.asset.point.x,
                    "z": entry.asset.point.z,
                    "value": entry.value,
                    "seen": entry.seen,
                    "expires_at": entry.seen + REMEMBER_FOR,
                })
            })
            .collect()
    }

    /// Snapshot active combat squads, missions, routes, and modes.
    pub fn snapshot_squads(&self, ai: &Native, tracer: &Tracer) -> Vec<Value> {
        self.squads
            .iter()
            .map(|squad| {
                let members: Vec<Value> = squad
                    .members
                    .iter()
                    .map(|&id| {
                        let p = ai.point(id);
                        json!({
                            "id": id,
                            "key": tracer.unit_key(id),
                            "x": p.x,
                            "z": p.z,
                        })
                    })
                    .collect();
                let mission = squad.mission().map(|m| {
                    json!({
                        "source": format!("{:?}", m.target.source),
                        "x": m.target.point.x,
                        "z": m.target.point.z,
                        "unit": m.target.unit,
                        "value": m.target.value,
                        "probe": m.target.probe.map(|p| format!("{p:?}")),
                        "approach_from": [m.approach_from.x, m.approach_from.z],
                    })
                });
                let mode = match squad.last_mode {
                    SquadMode::Pincer => "pincer",
                    SquadMode::Kite => "kite",
                    SquadMode::March => "march",
                    SquadMode::Line => "line",
                    SquadMode::Withdraw => "withdraw",
                    SquadMode::Idle => "idle",
                };
                json!({
                    "id": squad.id,
                    "def": ai.name(squad.def),
                    "members": members,
                    "depart_at": squad.depart_at,
                    "mission": mission,
                    "waypoint": squad.last_waypoint.map(|p| [p.x, p.z]),
                    "mode": mode,
                    "posture": format!("{:?}", squad.engagement.posture()),
                    "decision_id": squad.last_decision,
                })
            })
            .collect()
    }

    /// Snapshot the predicted threat maps.
    pub fn snapshot_forecast(&self) -> Value {
        self.threat_map.snapshot()
    }
}
