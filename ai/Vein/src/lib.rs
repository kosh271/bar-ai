//! Vein's native entry point. Recoil calls handleEvent with a topic and an
//! untyped pointer. Decode the event here and keep the planning code in safe
//! Rust. Each team retains a Bot until the engine releases the instance.

#![allow(
    non_snake_case,
    reason = "Recoil expects the crate to build SkirmishAI.dll"
)]

mod air_model;
mod assault;
mod assault_target;
mod bot;
mod callbacks;
mod chokepoint;
mod defense;
mod defense_layout;
mod defense_model;
mod economy;
mod egress;
mod factory;
mod high_ground;
mod hysteresis;
mod metal_map;
mod mission_model;
mod native;
mod navigation;
mod perceptron;
mod placement;
mod pressure;
mod production;
mod squad;
mod strategy;
mod tech_model;
mod technology;
mod terrain;
mod threat;
mod trace;

use bot::Bot;
use native::{InitEvent, Native};
use std::collections::BTreeMap;
use std::ffi::c_void;
use std::io::{self, Write};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::Mutex;

static INSTANCES: Mutex<BTreeMap<i32, Bot>> = Mutex::new(BTreeMap::new());
const EVENT_INIT: i32 = 1;
const EVENT_RELEASE: i32 = 2;
const EVENT_UPDATE: i32 = 3;
const EVENT_UNIT_CREATED: i32 = 5;
const EVENT_UNIT_MOVE_FAILED: i32 = 8;
const EVENT_UNIT_DESTROYED: i32 = 10;
const EVENT_ENEMY_DESTROYED: i32 = 18;

#[repr(C)]
struct UnitCreatedEvent {
    unit: native::UnitId,
    builder: native::UnitId,
}

/// Recoil's C interface calls this with the payload declared for the given event topic.
///
/// # Safety
///
/// The engine must supply live payload and callback pointers matching the supported ABI.
#[unsafe(export_name = "handleEvent")]
pub unsafe extern "C" fn handle_event(id: i32, topic: i32, data: *const c_void) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Ok(mut instances) = INSTANCES.lock() else {
            return -1;
        };
        match topic {
            EVENT_INIT => {
                let Some(event) = (unsafe { data.cast::<InitEvent>().as_ref() }) else {
                    return -1;
                };
                if id != event.id {
                    return -1;
                }
                let ai = match Native::connect(event) {
                    Ok(ai) => ai,
                    Err(error) => {
                        let _ = writeln!(
                            io::stderr(),
                            "Vein | initialization failed: {error} [ai={id}]"
                        );
                        return -1;
                    }
                };
                instances.insert(id, Bot::new(ai));
            }
            EVENT_RELEASE => {
                instances.remove(&id);
            }
            EVENT_UPDATE => {
                let Some(&frame) = (unsafe { data.cast::<i32>().as_ref() }) else {
                    return -1;
                };
                if let Some(bot) = instances.get_mut(&id) {
                    bot.update(frame);
                }
            }
            EVENT_UNIT_CREATED => {
                let Some(event) = (unsafe { data.cast::<UnitCreatedEvent>().as_ref() }) else {
                    return -1;
                };
                if let Some(bot) = instances.get_mut(&id) {
                    bot.unit_created(event.unit, event.builder);
                }
            }
            EVENT_UNIT_MOVE_FAILED | EVENT_UNIT_DESTROYED | EVENT_ENEMY_DESTROYED => {
                // Both events begin with the affected unit ID.
                let Some(&unit) = (unsafe { data.cast::<native::UnitId>().as_ref() }) else {
                    return -1;
                };
                if let Some(bot) = instances.get_mut(&id) {
                    match topic {
                        EVENT_UNIT_MOVE_FAILED => bot.unit_move_failed(unit),
                        EVENT_UNIT_DESTROYED => bot.unit_destroyed(unit),
                        _ => bot.enemy_destroyed(unit),
                    }
                }
            }
            _ => (),
        }
        0
    }))
    .unwrap_or(-1)
}
