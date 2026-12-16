use std::collections::HashMap;
use std::ffi::{c_int, c_void};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::{Mutex, OnceLock};

use recoil_ai_sdk::{Callback, ERROR_SHIFT, sys};

static INSTANCES: OnceLock<Mutex<HashMap<c_int, ScratchAi>>> = OnceLock::new();

fn instances() -> &'static Mutex<HashMap<c_int, ScratchAi>> {
    INSTANCES.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Minimal native Rust Skirmish AI entry point using `recoil_ai_sdk`.
pub struct ScratchAi {
    pub skirmish_ai_id: c_int,
    pub cb: Callback,
    pub team_id: c_int,
    pub ally_team_id: c_int,
    pub profile_name: String,
}

impl ScratchAi {
    /// Construct an AI instance from Recoil's callback table.
    pub fn new(skirmish_ai_id: c_int, inner_callback: *const sys::SSkirmishAICallback) -> Self {
        let cb = Callback::new(skirmish_ai_id, inner_callback);
        Self {
            skirmish_ai_id,
            cb,
            team_id: cb.team_id(),
            ally_team_id: cb.my_ally_team(),
            profile_name: "default".to_owned(),
        }
    }

    /// Write a line to the BAR / Recoil infolog for this AI instance.
    pub fn log(&self, message: &str) {
        self.cb.log(message);
    }

    /// Read a configured AI option value from `AIOptions.lua` / game setup.
    pub fn option_value(&self, key: &str) -> Option<String> {
        self.cb.option_value(key)
    }

    /// Read an AI info entry from `AIInfo.lua`.
    pub fn info_value(&self, key: &str) -> Option<String> {
        self.cb.info_value(key)
    }

    /// Dispatch a single Recoil `EVENT_*` callback.
    pub fn handle_event(&mut self, topic: c_int, data: *const c_void) -> c_int {
        match topic {
            sys::EVENT_INIT if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SInitEvent) };
                self.on_init(event);
            }
            sys::EVENT_RELEASE if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SReleaseEvent) };
                self.on_release(event);
            }
            sys::EVENT_UPDATE if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SUpdateEvent) };
                self.on_update(event);
            }
            sys::EVENT_UNIT_CREATED if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SUnitCreatedEvent) };
                self.on_unit_created(event);
            }
            sys::EVENT_UNIT_FINISHED if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SUnitFinishedEvent) };
                self.on_unit_finished(event);
            }
            sys::EVENT_UNIT_IDLE if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SUnitIdleEvent) };
                self.on_unit_idle(event);
            }
            sys::EVENT_UNIT_DAMAGED if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SUnitDamagedEvent) };
                self.on_unit_damaged(event);
            }
            sys::EVENT_UNIT_DESTROYED if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SUnitDestroyedEvent) };
                self.on_unit_destroyed(event);
            }
            sys::EVENT_ENEMY_ENTER_LOS if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SEnemyEnterLOSEvent) };
                self.on_enemy_enter_los(event);
            }
            sys::EVENT_ENEMY_LEAVE_LOS if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SEnemyLeaveLOSEvent) };
                self.on_enemy_leave_los(event);
            }
            sys::EVENT_ENEMY_DESTROYED if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SEnemyDestroyedEvent) };
                self.on_enemy_destroyed(event);
            }
            sys::EVENT_MESSAGE if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SMessageEvent) };
                self.on_message(event);
            }
            sys::EVENT_LUA_MESSAGE if !data.is_null() => {
                let event = unsafe { &*(data as *const sys::SLuaMessageEvent) };
                self.on_lua_message(event);
            }
            _ => {}
        }
        0
    }

    fn on_init(&mut self, _event: &sys::SInitEvent) {
        if let Some(profile) = self.option_value("profile") {
            self.profile_name = profile;
        }
        let ai_name = self.info_value("name").unwrap_or_else(|| "ScratchRustAI".to_owned());
        self.log(&format!("Load profile: {}", self.profile_name));
        self.log(&format!("{ai_name} ({}) initialized!", self.team_id));
    }

    fn on_release(&mut self, _event: &sys::SReleaseEvent) {
        // event.reason indicates why the AI was released.
    }

    fn on_update(&mut self, _event: &sys::SUpdateEvent) {
        // event.frame increments once per simulation frame (30 frames/second).
    }

    fn on_unit_created(&mut self, _event: &sys::SUnitCreatedEvent) {
        // event.unit, event.builder
    }

    fn on_unit_finished(&mut self, _event: &sys::SUnitFinishedEvent) {
        // event.unit
    }

    fn on_unit_idle(&mut self, _event: &sys::SUnitIdleEvent) {
        // event.unit
    }

    fn on_unit_damaged(&mut self, _event: &sys::SUnitDamagedEvent) {
        // event.unit, event.attacker, event.damage, event.dir_posF3, event.weaponDefId, event.paralyzer
    }

    fn on_unit_destroyed(&mut self, _event: &sys::SUnitDestroyedEvent) {
        // event.unit, event.attacker
    }

    fn on_enemy_enter_los(&mut self, _event: &sys::SEnemyEnterLOSEvent) {
        // event.enemy
    }

    fn on_enemy_leave_los(&mut self, _event: &sys::SEnemyLeaveLOSEvent) {
        // event.enemy
    }

    fn on_enemy_destroyed(&mut self, _event: &sys::SEnemyDestroyedEvent) {
        // event.enemy, event.attacker
    }

    fn on_message(&mut self, _event: &sys::SMessageEvent) {
        // event.player, event.message
    }

    fn on_lua_message(&mut self, _event: &sys::SLuaMessageEvent) {
        // event.inData
    }
}

/// Exported Recoil C AI lifecycle hook: create an AI instance for `skirmish_ai_id`.
///
/// # Safety
/// Must only be called by the Recoil engine with a valid `inner_callback` pointer.
#[no_mangle]
pub unsafe extern "C" fn init(
    skirmish_ai_id: c_int,
    inner_callback: *const sys::SSkirmishAICallback,
) -> c_int {
    catch_unwind(AssertUnwindSafe(|| {
        let ai = ScratchAi::new(skirmish_ai_id, inner_callback);
        let mut map = instances().lock().unwrap_or_else(|err| err.into_inner());
        map.insert(skirmish_ai_id, ai);
        0
    }))
    .unwrap_or(ERROR_SHIFT + 1)
}

/// Exported Recoil C AI lifecycle hook: destroy the AI instance for `skirmish_ai_id`.
#[no_mangle]
pub extern "C" fn release(skirmish_ai_id: c_int) -> c_int {
    catch_unwind(AssertUnwindSafe(|| {
        let mut map = instances().lock().unwrap_or_else(|err| err.into_inner());
        map.remove(&skirmish_ai_id);
        0
    }))
    .unwrap_or(ERROR_SHIFT + 1)
}

/// Exported Recoil C AI lifecycle hook: handle an engine event for `skirmish_ai_id`.
///
/// # Safety
/// Must only be called by the Recoil engine with `data` matching `topic`.
#[no_mangle]
pub unsafe extern "C" fn handleEvent(
    skirmish_ai_id: c_int,
    topic: c_int,
    data: *const c_void,
) -> c_int {
    catch_unwind(AssertUnwindSafe(|| {
        let mut map = instances().lock().unwrap_or_else(|err| err.into_inner());
        match map.get_mut(&skirmish_ai_id) {
            Some(ai) => ai.handle_event(topic, data),
            None => ERROR_SHIFT + 1,
        }
    }))
    .unwrap_or(ERROR_SHIFT + 1)
}
