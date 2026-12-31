//! Safe Rust wrapper and raw C ABI bindings for the Recoil (`recoil_2026.09.03`) Skirmish AI interface.

pub mod sys;

use std::ffi::{CStr, CString, c_char, c_float, c_int, c_short};

/// Standard Recoil error offset returned by `init`, `release`, and `handleEvent` on failure.
pub const ERROR_SHIFT: c_int = 100;

/// Read a non-empty C string pointer into an owned Rust `String`.
///
/// # Safety
/// `ptr` must be null or point to a valid NUL-terminated C string.
pub unsafe fn read_c_str(ptr: *const c_char) -> Option<String> {
    if ptr.is_null() {
        return None;
    }
    let text = unsafe { CStr::from_ptr(ptr) }.to_string_lossy().into_owned();
    if text.is_empty() { None } else { Some(text) }
}

/// Read a C string pointer into an owned Rust `String`, returning an empty string when null.
///
/// # Safety
/// `ptr` must be null or point to a valid NUL-terminated C string.
pub unsafe fn read_c_str_allow_empty(ptr: *const c_char) -> String {
    if ptr.is_null() {
        return String::new();
    }
    unsafe { CStr::from_ptr(ptr) }.to_string_lossy().into_owned()
}

/// Safe wrapper around Recoil's `SSkirmishAICallback` function-pointer table.
#[derive(Copy, Clone)]
pub struct Callback {
    skirmish_ai_id: c_int,
    ptr: *const sys::SSkirmishAICallback,
}

unsafe impl Send for Callback {}

impl Callback {
    /// Wrap a raw `SSkirmishAICallback` pointer for `skirmish_ai_id`.
    ///
    /// # Safety
    /// `ptr` must be null or point to a valid, engine-owned `SSkirmishAICallback` table
    /// whose function pointers remain valid for the lifetime of this `Callback`.
    pub unsafe fn new(skirmish_ai_id: c_int, ptr: *const sys::SSkirmishAICallback) -> Self {
        Self {
            skirmish_ai_id,
            ptr,
        }
    }

    pub fn skirmish_ai_id(&self) -> c_int {
        self.skirmish_ai_id
    }

    pub fn is_valid(&self) -> bool {
        !self.ptr.is_null()
    }

    pub fn has_unit_pos(&self) -> bool {
        self.raw().and_then(|cb| cb.Unit_getPos).is_some()
    }

    pub(crate) fn raw(&self) -> Option<&sys::SSkirmishAICallback> {
        unsafe { self.ptr.as_ref() }
    }

    pub fn team_id(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.SkirmishAI_getTeamId)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn my_ally_team(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Game_getMyAllyTeam)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn option_value(&self, key: &str) -> Option<String> {
        let cb = self.raw()?;
        let getter = cb.SkirmishAI_OptionValues_getValueByKey?;
        let c_key = CString::new(key).ok()?;
        let ptr = unsafe { getter(self.skirmish_ai_id, c_key.as_ptr()) };
        unsafe { read_c_str(ptr) }
    }

    pub fn info_value(&self, key: &str) -> Option<String> {
        let cb = self.raw()?;
        let getter = cb.SkirmishAI_Info_getValueByKey?;
        let c_key = CString::new(key).ok()?;
        let ptr = unsafe { getter(self.skirmish_ai_id, c_key.as_ptr()) };
        unsafe { read_c_str(ptr) }
    }

    pub fn log(&self, message: &str) {
        let Some(cb) = self.raw() else { return };
        let Some(log_fn) = cb.Log_log else { return };
        let sanitized = message.replace('\0', " ");
        if let Ok(c_msg) = CString::new(sanitized) {
            unsafe { log_fn(self.skirmish_ai_id, c_msg.as_ptr()) };
        }
    }

    pub fn current_frame(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Game_getCurrentFrame)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn setup_script(&self) -> String {
        self.raw()
            .and_then(|cb| cb.Game_getSetupScript)
            .map_or_else(String::new, |f| unsafe {
                read_c_str_allow_empty(f(self.skirmish_ai_id))
            })
    }

    pub fn rules_param_float(&self, key: &str, default: f32) -> f32 {
        let Some(cb) = self.raw() else {
            return default;
        };
        let Some(getter) = cb.Game_getRulesParamFloat else {
            return default;
        };
        let Ok(c_key) = CString::new(key) else {
            return default;
        };
        unsafe { getter(self.skirmish_ai_id, c_key.as_ptr(), default) }
    }

    pub fn rules_param_string(&self, key: &str, default: &str) -> Option<String> {
        let cb = self.raw()?;
        let getter = cb.Game_getRulesParamString?;
        let c_key = CString::new(key).ok()?;
        let c_def = CString::new(default).ok()?;
        let ptr = unsafe { getter(self.skirmish_ai_id, c_key.as_ptr(), c_def.as_ptr()) };
        unsafe { read_c_str(ptr) }
    }

    pub fn send_start_position(&self, ready: bool, mut pos: [f32; 3]) -> c_int {
        let Some(handle_cmd) = self.raw().and_then(|cb| cb.Engine_handleCommand) else {
            return ERROR_SHIFT + 1;
        };
        let mut cmd = sys::SSendStartPosCommand {
            ready,
            pos_posF3: pos.as_mut_ptr(),
        };
        unsafe {
            handle_cmd(
                self.skirmish_ai_id,
                sys::COMMAND_TO_ID_ENGINE,
                -1,
                sys::COMMAND_SEND_START_POS,
                (&mut cmd as *mut sys::SSendStartPosCommand).cast(),
            )
        }
    }

    pub fn send_text_message(&self, text: &str, zone: c_int) -> c_int {
        let Some(handle_cmd) = self.raw().and_then(|cb| cb.Engine_handleCommand) else {
            return ERROR_SHIFT + 1;
        };
        let Ok(c_text) = CString::new(text.replace('\0', " ")) else {
            return ERROR_SHIFT + 1;
        };
        let mut cmd = sys::SSendTextMessageCommand {
            text: c_text.as_ptr(),
            zone,
        };
        unsafe {
            handle_cmd(
                self.skirmish_ai_id,
                sys::COMMAND_TO_ID_ENGINE,
                -1,
                sys::COMMAND_SEND_TEXT_MESSAGE,
                (&mut cmd as *mut sys::SSendTextMessageCommand).cast(),
            )
        }
    }

    pub fn path_separator(&self) -> char {
        self.raw()
            .and_then(|cb| cb.DataDirs_getPathSeparator)
            .map(|f| unsafe { f(self.skirmish_ai_id) as u8 as char })
            .filter(|&c| c != '\0')
            .unwrap_or(std::path::MAIN_SEPARATOR)
    }

    pub fn locate_path(
        &self,
        rel_path: &str,
        writeable: bool,
        create: bool,
        dir: bool,
        common: bool,
    ) -> Option<String> {
        let locate = self.raw()?.DataDirs_locatePath?;
        let c_rel = CString::new(rel_path).ok()?;
        let mut buf = vec![0 as c_char; 2048];
        let found = unsafe {
            locate(
                self.skirmish_ai_id,
                buf.as_mut_ptr(),
                (buf.len() - 1) as c_int,
                c_rel.as_ptr(),
                writeable,
                create,
                dir,
                common,
            )
        };
        if let Some(last) = buf.last_mut() {
            *last = 0;
        }
        if found {
            unsafe { read_c_str(buf.as_ptr()) }
        } else {
            None
        }
    }

    pub fn config_dir(&self) -> Option<String> {
        let get_dir = self.raw()?.DataDirs_getConfigDir?;
        unsafe { read_c_str(get_dir(self.skirmish_ai_id)) }
    }

    pub fn map_width(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Map_getWidth)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn map_height(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Map_getHeight)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn water_damage(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getWaterDamage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn resource_by_name(&self, name: &str) -> Option<c_int> {
        let getter = self.raw()?.getResourceByName?;
        let c_name = CString::new(name).ok()?;
        let id = unsafe { getter(self.skirmish_ai_id, c_name.as_ptr()) };
        if id >= 0 { Some(id) } else { None }
    }

    pub fn max_resource(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getMaxResource)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn extractor_radius(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getExtractorRadius)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn height_map(&self) -> Vec<f32> {
        let Some(get_hm) = self.raw().and_then(|cb| cb.Map_getHeightMap) else {
            return Vec::new();
        };
        let size = unsafe { get_hm(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0.0f32; size as usize];
        let written = unsafe { get_hm(self.skirmish_ai_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn slope_map(&self) -> Vec<f32> {
        let Some(get_sm) = self.raw().and_then(|cb| cb.Map_getSlopeMap) else {
            return Vec::new();
        };
        let size = unsafe { get_sm(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0.0f32; size as usize];
        let written = unsafe { get_sm(self.skirmish_ai_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn resource_map_raw(&self, res_id: c_int) -> Vec<i16> {
        let Some(get_rm) = self.raw().and_then(|cb| cb.Map_getResourceMapRaw) else {
            return Vec::new();
        };
        let size = unsafe { get_rm(self.skirmish_ai_id, res_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_short; size as usize];
        let written = unsafe { get_rm(self.skirmish_ai_id, res_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn unit_defs(&self) -> Vec<c_int> {
        let Some(get_udefs) = self.raw().and_then(|cb| cb.getUnitDefs) else {
            return Vec::new();
        };
        let count = unsafe { get_udefs(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if count <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_int; count as usize];
        let written = unsafe { get_udefs(self.skirmish_ai_id, buf.as_mut_ptr(), count) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn features(&self) -> Vec<c_int> {
        let Some(get_feats) = self.raw().and_then(|cb| cb.getFeatures) else {
            return Vec::new();
        };
        Self::query_vec_with_probe(8192, |ptr, len| unsafe {
            get_feats(self.skirmish_ai_id, ptr, len)
        })
    }

    pub fn unit_def_extracts_resource(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getExtractsResource)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_pos(&self, unit_id: c_int) -> [f32; 3] {
        let mut out = [0.0f32; 3];
        if let Some(f) = self.raw().and_then(|cb| cb.Unit_getPos) {
            unsafe { f(self.skirmish_ai_id, unit_id, out.as_mut_ptr()) };
        }
        out
    }

    pub fn feature_def(&self, feature_id: c_int) -> Option<c_int> {
        let getter = self.raw()?.Feature_getDef?;
        let id = unsafe { getter(self.skirmish_ai_id, feature_id) };
        if id >= 0 { Some(id) } else { None }
    }

    pub fn feature_def_is_blocking(&self, fdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.FeatureDef_isBlocking)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, fdef_id) })
    }

    pub fn feature_position(&self, feature_id: c_int) -> [f32; 3] {
        let mut out = [0.0f32; 3];
        if let Some(f) = self.raw().and_then(|cb| cb.Feature_getPosition) {
            unsafe { f(self.skirmish_ai_id, feature_id, out.as_mut_ptr()) };
        }
        out
    }

    pub fn feature_def_x_size(&self, fdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.FeatureDef_getXSize)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, fdef_id) })
    }

    pub fn feature_def_z_size(&self, fdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.FeatureDef_getZSize)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, fdef_id) })
    }

    // --- Mod / Game / Team queries ---

    pub fn mod_hash(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Mod_getHash)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn mod_reclaim_unit_efficiency(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Mod_getReclaimUnitEfficiency)
            .map_or(1.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn map_checksum(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Map_getChecksum)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn game_is_debug_mode(&self) -> bool {
        self.raw()
            .and_then(|cb| cb.Game_isDebugModeEnabled)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn teams_count(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Game_getTeams)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn team_ally_team(&self, other_team_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Game_getTeamAllyTeam)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, other_team_id) })
    }

    pub fn allied_teams(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.getAlliedTeams) else {
            return Vec::new();
        };
        Self::query_vec_with_probe(256, |ptr, len| unsafe {
            f(self.skirmish_ai_id, ptr, len)
        })
    }

    pub fn enemy_teams(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.getEnemyTeams) else {
            return Vec::new();
        };
        Self::query_vec_with_probe(256, |ptr, len| unsafe {
            f(self.skirmish_ai_id, ptr, len)
        })
    }

    pub fn team_resource_current(&self, team_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Game_getTeamResourceCurrent)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, team_id, res_id) })
    }

    pub fn team_resource_income(&self, team_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Game_getTeamResourceIncome)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, team_id, res_id) })
    }

    pub fn team_resource_usage(&self, team_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Game_getTeamResourceUsage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, team_id, res_id) })
    }

    pub fn team_resource_storage(&self, team_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Game_getTeamResourceStorage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, team_id, res_id) })
    }

    pub fn team_resource_pull(&self, team_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Game_getTeamResourcePull)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, team_id, res_id) })
    }

    pub fn min_wind(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getMinWind)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn max_wind(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getMaxWind)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn cur_wind(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getCurWind)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn tidal_strength(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getTidalStrength)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn gravity(&self) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getGravity)
            .map_or(120.0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn elevation_at(&self, x: f32, z: f32) -> f32 {
        self.raw()
            .and_then(|cb| cb.Map_getElevationAt)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, x, z) })
    }

    // --- Economy queries ---

    pub fn economy_current(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getCurrent)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn economy_income(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getIncome)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn economy_usage(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getUsage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn economy_storage(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getStorage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn economy_pull(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getPull)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn economy_share(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getShare)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    pub fn economy_excess(&self, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Economy_getExcess)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, res_id) })
    }

    // --- UnitDef / MoveData / WeaponDef queries ---

    pub fn unit_def_by_name(&self, name: &str) -> Option<c_int> {
        let getter = self.raw()?.getUnitDefByName?;
        let c_name = CString::new(name).ok()?;
        let id = unsafe { getter(self.skirmish_ai_id, c_name.as_ptr()) };
        if id >= 0 { Some(id) } else { None }
    }

    pub fn unit_def_name(&self, unit_def_id: c_int) -> Option<String> {
        let getter = self.raw()?.UnitDef_getName?;
        unsafe { read_c_str(getter(self.skirmish_ai_id, unit_def_id)) }
    }

    pub fn unit_def_human_name(&self, unit_def_id: c_int) -> Option<String> {
        let getter = self.raw()?.UnitDef_getHumanName?;
        unsafe { read_c_str(getter(self.skirmish_ai_id, unit_def_id)) }
    }

    pub fn unit_def_cost(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getCost)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_build_time(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getBuildTime)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_health(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getHealth)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_speed(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getSpeed)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_category(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getCategory)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_category_string(&self, unit_def_id: c_int) -> String {
        self.raw()
            .and_then(|cb| cb.UnitDef_getCategoryString)
            .map_or_else(String::new, |f| unsafe {
                read_c_str_allow_empty(f(self.skirmish_ai_id, unit_def_id))
            })
    }

    pub fn unit_def_build_speed(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getBuildSpeed)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_build_distance(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getBuildDistance)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_build_options(&self, unit_def_id: c_int) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.UnitDef_getBuildOptions) else {
            return Vec::new();
        };
        Self::query_vec_with_probe(256, |ptr, len| unsafe {
            f(self.skirmish_ai_id, unit_def_id, ptr, len)
        })
    }

    pub fn unit_def_custom_params(&self, unit_def_id: c_int) -> Vec<(String, String)> {
        const MAX_CUSTOM_PARAMS: c_int = 8192;
        let Some(f) = self.raw().and_then(|cb| cb.UnitDef_getCustomParams) else {
            return Vec::new();
        };
        let count = unsafe { f(self.skirmish_ai_id, unit_def_id, std::ptr::null_mut(), std::ptr::null_mut()) };
        if count <= 0 || count > MAX_CUSTOM_PARAMS {
            return Vec::new();
        }
        let n = count as usize;
        let mut keys: Vec<*const c_char> = vec![std::ptr::null(); n];
        let mut vals: Vec<*const c_char> = vec![std::ptr::null(); n];
        let written = unsafe { f(self.skirmish_ai_id, unit_def_id, keys.as_mut_ptr(), vals.as_mut_ptr()) };
        if written <= 0 {
            return Vec::new();
        }
        let actual = (written as usize).min(n);
        let mut out = Vec::with_capacity(actual);
        for i in 0..actual {
            let k = unsafe { read_c_str_allow_empty(keys[i]) };
            let v = unsafe { read_c_str_allow_empty(vals[i]) };
            if !k.is_empty() {
                out.push((k, v));
            }
        }
        out
    }

    pub fn unit_def_x_size(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getXSize)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_z_size(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getZSize)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_wind_gen(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getWindResourceGenerator)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_tidal_gen(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getTidalResourceGenerator)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_resource_make(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getResourceMake)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_makes_resource(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getMakesResource)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_upkeep(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getUpkeep)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_storage(&self, unit_def_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getStorage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, res_id) })
    }

    pub fn unit_def_is_need_geo(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isNeedGeo)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_can_manual_fire(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_canManualFire)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_can_resurrect(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToResurrect)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_can_capture(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToCapture)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_targeting_facility(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isTargetingFacility)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_shield_def(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getShieldDef)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_stockpile_def(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getStockpileDef)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_death_explosion_weapon_def(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getDeathExplosion)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_self_d_explosion_weapon_def(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getSelfDExplosion)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_self_d_countdown(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getSelfDCountdown)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_transport_capacity(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getTransportCapacity)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_transport_mass(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getTransportMass)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_transport_size(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getTransportSize)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_not_transportable(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isNotTransportable)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_transport_by_enemy(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isTransportByEnemy)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_los_radius(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getLosRadius)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_radar_radius(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getRadarRadius)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_sonar_radius(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getSonarRadius)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_jammer_radius(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getJammerRadius)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_can_cloak(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToCloak)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_cloak_cost(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getCloakCost)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_cloak_cost_moving(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getCloakCostMoving)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_kamikaze(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToKamikaze)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_fly(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToFly)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_move(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToMove)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_hover(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isAbleToHover)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_floater(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isFloater)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_min_water_depth(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getMinWaterDepth)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_max_water_depth(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getMaxWaterDepth)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_builder(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isBuilder)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_is_hover_attack(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isHoverAttack)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_wanted_height(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getWantedHeight)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_max_weapon_range(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_getMaxWeaponRange)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_move_data_available(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_isMoveDataAvailable)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_move_data_max_slope(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_MoveData_getMaxSlope)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_move_data_depth(&self, unit_def_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_MoveData_getDepth)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_move_data_speed_mod_class(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_MoveData_getSpeedModClass)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_move_data_is_submarine(&self, unit_def_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.UnitDef_MoveData_isSubMarine)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_weapon_mounts(&self, unit_def_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_getWeaponMounts)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id) })
    }

    pub fn unit_def_weapon_mount_def(&self, unit_def_id: c_int, mount_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_WeaponMount_getWeaponDef)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, mount_id) })
    }

    pub fn unit_def_weapon_mount_only_target_category(&self, unit_def_id: c_int, mount_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_WeaponMount_getOnlyTargetCategory)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, mount_id) })
    }

    pub fn unit_def_weapon_mount_bad_target_category(&self, unit_def_id: c_int, mount_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.UnitDef_WeaponMount_getBadTargetCategory)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, mount_id) })
    }

    pub fn unit_def_weapon_mount_max_angle_dif(&self, unit_def_id: c_int, mount_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.UnitDef_WeaponMount_getMaxAngleDif)
            .map_or(-1.0, |f| unsafe { f(self.skirmish_ai_id, unit_def_id, mount_id) })
    }

    pub fn weapon_def_range(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getRange)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_aoe(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getAreaOfEffect)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_reload(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getReload)
            .map_or(1.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_salvo_size(&self, wdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getSalvoSize)
            .map_or(1, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_projectiles_per_shot(&self, wdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getProjectilesPerShot)
            .map_or(1, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_projectile_speed(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getProjectileSpeed)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_damage_types(&self, wdef_id: c_int) -> Vec<f32> {
        let Some(f) = self.raw().and_then(|cb| cb.WeaponDef_Damage_getTypes) else {
            return Vec::new();
        };
        Self::query_vec_with_probe(64, |ptr, len| unsafe {
            f(self.skirmish_ai_id, wdef_id, ptr, len)
        })
    }

    pub fn weapon_def_cost(&self, wdef_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getCost)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id, res_id) })
    }

    pub fn weapon_def_is_paralyzer(&self, wdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.WeaponDef_isParalyzer)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_is_shield(&self, wdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.WeaponDef_isShield)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_is_dropped(&self, wdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.WeaponDef_isDropped)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_is_water_weapon(&self, wdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.WeaponDef_isWaterWeapon)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_is_tracks(&self, wdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.WeaponDef_isTracks)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_is_large_beam_laser(&self, wdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.WeaponDef_isLargeBeamLaser)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_beam_time(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getBeamTime)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_interceptor(&self, wdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getInterceptor)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_targetable(&self, wdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getTargetable)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_coverage_range(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getCoverageRange)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_height_boost_factor(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getHeightBoostFactor)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_shield_radius(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_Shield_getRadius)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_shield_power(&self, wdef_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.WeaponDef_Shield_getPower)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    pub fn weapon_def_intercepted_by_shield_type(&self, wdef_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.WeaponDef_getInterceptedByShieldType)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, wdef_id) })
    }

    // --- Live Unit / Feature / Map queries ---

    fn query_vec_with_probe<T: Copy + Default>(
        fallback_cap: usize,
        mut call: impl FnMut(*mut T, c_int) -> c_int,
    ) -> Vec<T> {
        let count = call(std::ptr::null_mut(), -1);
        let cap = if count > 0 {
            count as usize
        } else if fallback_cap > 0 {
            fallback_cap
        } else {
            return Vec::new();
        };
        Self::query_vec_direct(cap, call)
    }

    fn query_vec_direct<T: Copy + Default>(
        cap: usize,
        mut call: impl FnMut(*mut T, c_int) -> c_int,
    ) -> Vec<T> {
        if cap == 0 {
            return Vec::new();
        }
        let mut buf = vec![T::default(); cap];
        let written = call(buf.as_mut_ptr(), cap as c_int);
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn unit_max(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getMax)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn unit_limit(&self) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getLimit)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id) })
    }

    pub fn team_units(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.getTeamUnits) else {
            return Vec::new();
        };
        let cap = self.unit_max().clamp(2048, 65536) as usize;
        Self::query_vec_direct(cap, |ptr, len| unsafe {
            f(self.skirmish_ai_id, ptr, len)
        })
    }

    pub fn friendly_units(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.getFriendlyUnits) else {
            return Vec::new();
        };
        let cap = self.unit_max().clamp(2048, 65536) as usize;
        Self::query_vec_direct(cap, |ptr, len| unsafe {
            f(self.skirmish_ai_id, ptr, len)
        })
    }

    pub fn enemy_units_in_radar_and_los(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.getEnemyUnitsInRadarAndLos) else {
            return Vec::new();
        };
        let cap = self.unit_max().clamp(2048, 65536) as usize;
        Self::query_vec_direct(cap, |ptr, len| unsafe {
            f(self.skirmish_ai_id, ptr, len)
        })
    }

    pub fn unit_def(&self, unit_id: c_int) -> Option<c_int> {
        let getter = self.raw()?.Unit_getDef?;
        let id = unsafe { getter(self.skirmish_ai_id, unit_id) };
        if id >= 0 { Some(id) } else { None }
    }

    pub fn unit_team(&self, unit_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getTeam)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_ally_team(&self, unit_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getAllyTeam)
            .map_or(-1, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_vel(&self, unit_id: c_int) -> [f32; 3] {
        let mut out = [0.0f32; 3];
        if let Some(f) = self.raw().and_then(|cb| cb.Unit_getVel) {
            unsafe { f(self.skirmish_ai_id, unit_id, out.as_mut_ptr()) };
        }
        out
    }

    pub fn unit_health(&self, unit_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_getHealth)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_max_health(&self, unit_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_getMaxHealth)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_build_progress(&self, unit_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_getBuildProgress)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_is_being_built(&self, unit_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.Unit_isBeingBuilt)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_is_cloaked(&self, unit_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.Unit_isCloaked)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_is_paralyzed(&self, unit_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.Unit_isParalyzed)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_paralyze_damage(&self, unit_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_getParalyzeDamage)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_experience(&self, unit_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_getExperience)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_stockpile(&self, unit_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getStockpile)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_stockpile_queued(&self, unit_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getStockpileQueued)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_current_commands_count(&self, unit_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getCurrentCommands)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_weapons_count(&self, unit_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_getWeapons)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_id) })
    }

    pub fn unit_weapon_reload_frame(&self, unit_id: c_int, weapon_id: c_int) -> c_int {
        self.raw()
            .and_then(|cb| cb.Unit_Weapon_getReloadFrame)
            .map_or(0, |f| unsafe { f(self.skirmish_ai_id, unit_id, weapon_id) })
    }

    pub fn unit_weapon_range(&self, unit_id: c_int, weapon_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_Weapon_getRange)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id, weapon_id) })
    }

    pub fn unit_weapon_shield_power(&self, unit_id: c_int, weapon_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Unit_Weapon_getShieldPower)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, unit_id, weapon_id) })
    }

    pub fn los_map(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.Map_getLosMap) else {
            return Vec::new();
        };
        let size = unsafe { f(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_int; size as usize];
        let written = unsafe { f(self.skirmish_ai_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn radar_map(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.Map_getRadarMap) else {
            return Vec::new();
        };
        let size = unsafe { f(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_int; size as usize];
        let written = unsafe { f(self.skirmish_ai_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn sonar_map(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.Map_getSonarMap) else {
            return Vec::new();
        };
        let size = unsafe { f(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_int; size as usize];
        let written = unsafe { f(self.skirmish_ai_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn jammer_map(&self) -> Vec<c_int> {
        let Some(f) = self.raw().and_then(|cb| cb.Map_getJammerMap) else {
            return Vec::new();
        };
        let size = unsafe { f(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_int; size as usize];
        let written = unsafe { f(self.skirmish_ai_id, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn speed_mod_map(&self, speed_mod_class: c_int) -> Vec<f32> {
        let Some(f) = self.raw().and_then(|cb| cb.Map_getSpeedModMap) else {
            return Vec::new();
        };
        let size = unsafe { f(self.skirmish_ai_id, speed_mod_class, std::ptr::null_mut(), -1) };
        if size <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0.0f32; size as usize];
        let written = unsafe { f(self.skirmish_ai_id, speed_mod_class, buf.as_mut_ptr(), size) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
    }

    pub fn is_possible_to_build_at(&self, unit_def_id: c_int, mut pos: [f32; 3], facing: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.Map_isPossibleToBuildAt)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, unit_def_id, pos.as_mut_ptr(), facing) })
    }

    pub fn find_closest_build_site(
        &self,
        unit_def_id: c_int,
        mut pos: [f32; 3],
        search_radius: f32,
        min_dist: c_int,
        facing: c_int,
    ) -> [f32; 3] {
        let mut out = [-1.0f32; 3];
        if let Some(f) = self.raw().and_then(|cb| cb.Map_findClosestBuildSite) {
            unsafe {
                f(
                    self.skirmish_ai_id,
                    unit_def_id,
                    pos.as_mut_ptr(),
                    search_radius,
                    min_dist,
                    facing,
                    out.as_mut_ptr(),
                )
            };
        }
        out
    }

    pub fn map_points(&self, include_allies: bool) -> Vec<([f32; 3], String)> {
        let Some(cb) = self.raw() else {
            return Vec::new();
        };
        let Some(get_points) = cb.Map_getPoints else {
            return Vec::new();
        };
        let count = unsafe { get_points(self.skirmish_ai_id, include_allies) };
        if count <= 0 {
            return Vec::new();
        }
        let mut out = Vec::with_capacity((count as usize).min(512));
        for i in 0..count.min(512) {
            let mut pos = [0.0f32; 3];
            if let Some(gp) = cb.Map_Point_getPosition {
                unsafe { gp(self.skirmish_ai_id, i, pos.as_mut_ptr()) };
            }
            let label = cb
                .Map_Point_getLabel
                .map_or_else(String::new, |gl| unsafe {
                    read_c_str_allow_empty(gl(self.skirmish_ai_id, i))
                });
            out.push((pos, label));
        }
        out
    }

    pub fn map_lines(&self, include_allies: bool) -> Vec<([f32; 3], [f32; 3])> {
        let Some(cb) = self.raw() else {
            return Vec::new();
        };
        let Some(get_lines) = cb.Map_getLines else {
            return Vec::new();
        };
        let count = unsafe { get_lines(self.skirmish_ai_id, include_allies) };
        if count <= 0 {
            return Vec::new();
        }
        let mut out = Vec::with_capacity((count as usize).min(1024));
        for i in 0..count.min(1024) {
            let mut p1 = [0.0f32; 3];
            let mut p2 = [0.0f32; 3];
            if let Some(g1) = cb.Map_Line_getFirstPosition {
                unsafe { g1(self.skirmish_ai_id, i, p1.as_mut_ptr()) };
            }
            if let Some(g2) = cb.Map_Line_getSecondPosition {
                unsafe { g2(self.skirmish_ai_id, i, p2.as_mut_ptr()) };
            }
            out.push((p1, p2));
        }
        out
    }

    pub fn feature_reclaim_left(&self, feature_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.Feature_getReclaimLeft)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, feature_id) })
    }

    pub fn feature_resurrect_def(&self, feature_id: c_int) -> Option<c_int> {
        let getter = self.raw()?.Feature_getResurrectDef?;
        let id = unsafe { getter(self.skirmish_ai_id, feature_id) };
        if id >= 0 { Some(id) } else { None }
    }

    pub fn feature_def_contained_resource(&self, fdef_id: c_int, res_id: c_int) -> f32 {
        self.raw()
            .and_then(|cb| cb.FeatureDef_getContainedResource)
            .map_or(0.0, |f| unsafe { f(self.skirmish_ai_id, fdef_id, res_id) })
    }

    pub fn feature_def_is_reclaimable(&self, fdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.FeatureDef_isReclaimable)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, fdef_id) })
    }

    pub fn feature_def_is_geothermal(&self, fdef_id: c_int) -> bool {
        self.raw()
            .and_then(|cb| cb.FeatureDef_isGeoThermal)
            .is_some_and(|f| unsafe { f(self.skirmish_ai_id, fdef_id) })
    }

    // --- Engine Commands (non-cheat) ---

    fn send_engine_cmd<T>(&self, topic: c_int, cmd: &mut T) -> c_int {
        let Some(handle_cmd) = self.raw().and_then(|cb| cb.Engine_handleCommand) else {
            return ERROR_SHIFT + 1;
        };
        unsafe {
            handle_cmd(
                self.skirmish_ai_id,
                sys::COMMAND_TO_ID_ENGINE,
                -1,
                topic,
                (cmd as *mut T).cast(),
            )
        }
    }

    pub fn unit_build(
        &self,
        unit_id: c_int,
        to_build_def_id: c_int,
        mut pos: [f32; 3],
        facing: c_int,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SBuildUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toBuildUnitDefId: to_build_def_id,
            buildPos_posF3: pos.as_mut_ptr(),
            facing,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_BUILD, &mut cmd)
    }

    pub fn unit_stop(&self, unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SStopUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_STOP, &mut cmd)
    }

    pub fn unit_wait(&self, unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SWaitUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_WAIT, &mut cmd)
    }

    pub fn unit_move(&self, unit_id: c_int, mut pos: [f32; 3], options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SMoveUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toPos_posF3: pos.as_mut_ptr(),
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_MOVE, &mut cmd)
    }

    pub fn unit_patrol(&self, unit_id: c_int, mut pos: [f32; 3], options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SPatrolUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toPos_posF3: pos.as_mut_ptr(),
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_PATROL, &mut cmd)
    }

    pub fn unit_fight(&self, unit_id: c_int, mut pos: [f32; 3], options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SFightUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toPos_posF3: pos.as_mut_ptr(),
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_FIGHT, &mut cmd)
    }

    pub fn unit_attack(&self, unit_id: c_int, target_unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SAttackUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toAttackUnitId: target_unit_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_ATTACK, &mut cmd)
    }

    pub fn unit_attack_area(
        &self,
        unit_id: c_int,
        mut pos: [f32; 3],
        radius: f32,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SAttackAreaUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toAttackPos_posF3: pos.as_mut_ptr(),
            radius,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_ATTACK_AREA, &mut cmd)
    }

    pub fn unit_guard(&self, unit_id: c_int, guard_unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SGuardUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toGuardUnitId: guard_unit_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_GUARD, &mut cmd)
    }

    pub fn unit_repair(&self, unit_id: c_int, repair_unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SRepairUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toRepairUnitId: repair_unit_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_REPAIR, &mut cmd)
    }

    pub fn unit_reclaim_unit(&self, unit_id: c_int, target_unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SReclaimUnitUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toReclaimUnitId: target_unit_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_RECLAIM_UNIT, &mut cmd)
    }

    pub fn unit_reclaim_feature(
        &self,
        unit_id: c_int,
        feature_id: c_int,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SReclaimFeatureUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toReclaimFeatureId: feature_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_RECLAIM_FEATURE, &mut cmd)
    }

    pub fn unit_reclaim_area(
        &self,
        unit_id: c_int,
        mut pos: [f32; 3],
        radius: f32,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SReclaimAreaUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            pos_posF3: pos.as_mut_ptr(),
            radius,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_RECLAIM_AREA, &mut cmd)
    }

    pub fn unit_resurrect(&self, unit_id: c_int, feature_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SResurrectUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toResurrectFeatureId: feature_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_RESURRECT, &mut cmd)
    }

    pub fn unit_resurrect_area(
        &self,
        unit_id: c_int,
        mut pos: [f32; 3],
        radius: f32,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SResurrectAreaUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            pos_posF3: pos.as_mut_ptr(),
            radius,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_RESURRECT_AREA, &mut cmd)
    }

    pub fn unit_capture(&self, unit_id: c_int, target_unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SCaptureUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toCaptureUnitId: target_unit_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_CAPTURE, &mut cmd)
    }

    pub fn unit_cloak(&self, unit_id: c_int, cloak: bool, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SCloakUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            cloak,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_CLOAK, &mut cmd)
    }

    pub fn unit_cmd_stockpile(&self, unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SStockpileUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_STOCKPILE, &mut cmd)
    }

    pub fn unit_d_gun_pos(&self, unit_id: c_int, mut pos: [f32; 3], options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SDGunPosUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            pos_posF3: pos.as_mut_ptr(),
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_D_GUN_POS, &mut cmd)
    }

    pub fn unit_set_fire_state(&self, unit_id: c_int, fire_state: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SSetFireStateUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            fireState: fire_state,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_SET_FIRE_STATE, &mut cmd)
    }

    pub fn unit_set_move_state(&self, unit_id: c_int, move_state: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SSetMoveStateUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            moveState: move_state,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_SET_MOVE_STATE, &mut cmd)
    }

    pub fn unit_set_trajectory(&self, unit_id: c_int, trajectory: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SSetTrajectoryUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            trajectory,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_SET_TRAJECTORY, &mut cmd)
    }

    pub fn unit_set_on_off(&self, unit_id: c_int, on: bool, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SSetOnOffUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            on,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_SET_ON_OFF, &mut cmd)
    }

    pub fn unit_set_repeat(&self, unit_id: c_int, repeat: bool, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SSetRepeatUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            repeat,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_SET_REPEAT, &mut cmd)
    }

    pub fn unit_load_units(
        &self,
        unit_id: c_int,
        to_load: &[c_int],
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        if to_load.is_empty() {
            return ERROR_SHIFT + 1;
        }
        let mut ids = to_load.to_vec();
        let mut cmd = sys::SLoadUnitsUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toLoadUnitIds: ids.as_mut_ptr(),
            toLoadUnitIds_size: ids.len() as c_int,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_LOAD_UNITS, &mut cmd)
    }

    pub fn unit_unload_unit(
        &self,
        unit_id: c_int,
        mut pos: [f32; 3],
        to_unload_unit_id: c_int,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SUnloadUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toPos_posF3: pos.as_mut_ptr(),
            toUnloadUnitId: to_unload_unit_id,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_UNLOAD_UNIT, &mut cmd)
    }

    pub fn unit_unload_units_area(
        &self,
        unit_id: c_int,
        mut pos: [f32; 3],
        radius: f32,
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SUnloadUnitsAreaUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            toPos_posF3: pos.as_mut_ptr(),
            radius,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_UNLOAD_UNITS_AREA, &mut cmd)
    }

    pub fn unit_self_destroy(&self, unit_id: c_int, options: c_short, timeout: c_int) -> c_int {
        let mut cmd = sys::SSelfDestroyUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_SELF_DESTROY, &mut cmd)
    }

    pub fn unit_custom(
        &self,
        unit_id: c_int,
        cmd_id: c_int,
        params: &mut [c_float],
        options: c_short,
        timeout: c_int,
    ) -> c_int {
        let mut cmd = sys::SCustomUnitCommand {
            unitId: unit_id,
            groupId: -1,
            options,
            timeOut: timeout,
            cmdId: cmd_id,
            params: if params.is_empty() {
                std::ptr::null_mut()
            } else {
                params.as_mut_ptr()
            },
            params_size: params.len() as c_int,
        };
        self.send_engine_cmd(sys::COMMAND_UNIT_CUSTOM, &mut cmd)
    }

    pub fn send_resources(&self, res_id: c_int, amount: f32, receiving_team_id: c_int) -> bool {
        let mut cmd = sys::SSendResourcesCommand {
            resourceId: res_id,
            amount,
            receivingTeamId: receiving_team_id,
            ret_isExecuted: false,
        };
        let rc = self.send_engine_cmd(sys::COMMAND_SEND_RESOURCES, &mut cmd);
        rc == 0 && cmd.ret_isExecuted
    }

    pub fn send_units(&self, unit_ids: &[c_int], receiving_team_id: c_int) -> c_int {
        if unit_ids.is_empty() {
            return 0;
        }
        let mut ids = unit_ids.to_vec();
        let mut cmd = sys::SSendUnitsCommand {
            unitIds: ids.as_mut_ptr(),
            unitIds_size: ids.len() as c_int,
            receivingTeamId: receiving_team_id,
            ret_sentUnits: 0,
        };
        let rc = self.send_engine_cmd(sys::COMMAND_SEND_UNITS, &mut cmd);
        if rc == 0 { cmd.ret_sentUnits } else { 0 }
    }

    pub fn trace_ray(&self, mut pos: [f32; 3], mut dir: [f32; 3], len: f32, src_unit_id: c_int, flags: c_int) -> c_int {
        let mut cmd = sys::STraceRayCommand {
            rayPos_posF3: pos.as_mut_ptr(),
            rayDir_posF3: dir.as_mut_ptr(),
            rayLen: len,
            srcUnitId: src_unit_id,
            ret_hitUnitId: -1,
            flags,
        };
        let rc = self.send_engine_cmd(sys::COMMAND_TRACE_RAY, &mut cmd);
        if rc == 0 { cmd.ret_hitUnitId } else { -1 }
    }

    pub fn drawer_point_add(&self, mut pos: [f32; 3], label: &str) -> c_int {
        let Ok(c_label) = CString::new(label.replace('\0', " ")) else {
            return ERROR_SHIFT + 1;
        };
        let mut cmd = sys::SAddPointDrawCommand {
            pos_posF3: pos.as_mut_ptr(),
            label: c_label.as_ptr(),
        };
        self.send_engine_cmd(sys::COMMAND_DRAWER_POINT_ADD, &mut cmd)
    }

    pub fn drawer_line_add(&self, mut from: [f32; 3], mut to: [f32; 3]) -> c_int {
        let mut cmd = sys::SAddLineDrawCommand {
            posFrom_posF3: from.as_mut_ptr(),
            posTo_posF3: to.as_mut_ptr(),
        };
        self.send_engine_cmd(sys::COMMAND_DRAWER_LINE_ADD, &mut cmd)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::ffi::c_void;

    thread_local! {
        static LOGS: RefCell<Vec<String>> = const { RefCell::new(Vec::new()) };
        static START_CMDS: RefCell<Vec<(bool, [f32; 3])>> = const { RefCell::new(Vec::new()) };
        static TEXT_CMDS: RefCell<Vec<(String, c_int)>> = const { RefCell::new(Vec::new()) };
    }

    unsafe extern "C" fn mock_log(_id: c_int, msg: *const c_char) {
        let s = unsafe { CStr::from_ptr(msg) }.to_string_lossy().into_owned();
        LOGS.with(|l| l.borrow_mut().push(s));
    }
    unsafe extern "C" fn mock_rules_float(_id: c_int, _k: *const c_char, def: f32) -> f32 {
        def + 5.0
    }
    unsafe extern "C" fn mock_rules_string(
        _id: c_int,
        _k: *const c_char,
        _def: *const c_char,
    ) -> *const c_char {
        b"TestName\0".as_ptr().cast()
    }
    unsafe extern "C" fn mock_height_map(
        _id: c_int,
        heights: *mut f32,
        size_max: c_int,
    ) -> c_int {
        if !heights.is_null() && size_max >= 3 {
            unsafe {
                *heights.add(0) = 1.0;
                *heights.add(1) = 2.0;
                *heights.add(2) = 3.0;
            }
        }
        3
    }
    unsafe extern "C" fn mock_slope_map(_id: c_int, slopes: *mut f32, size_max: c_int) -> c_int {
        if !slopes.is_null() && size_max >= 2 {
            unsafe {
                *slopes.add(0) = 0.1;
                *slopes.add(1) = 0.2;
            }
        }
        2
    }
    unsafe extern "C" fn mock_unit_defs(_id: c_int, ids: *mut c_int, size_max: c_int) -> c_int {
        if !ids.is_null() && size_max >= 2 {
            unsafe {
                *ids.add(0) = 11;
                *ids.add(1) = 22;
            }
        }
        2
    }
    unsafe extern "C" fn mock_features(_id: c_int, ids: *mut c_int, size_max: c_int) -> c_int {
        if !ids.is_null() && size_max >= 1 {
            unsafe {
                *ids.add(0) = 7;
            }
        }
        1
    }
    unsafe extern "C" fn mock_handle_cmd(
        _id: c_int,
        _to: c_int,
        _cmd: c_int,
        topic: c_int,
        data: *mut c_void,
    ) -> c_int {
        if topic == sys::COMMAND_SEND_START_POS && !data.is_null() {
            let c = unsafe { &*(data as *const sys::SSendStartPosCommand) };
            let p = unsafe { [*c.pos_posF3, *c.pos_posF3.add(1), *c.pos_posF3.add(2)] };
            START_CMDS.with(|v| v.borrow_mut().push((c.ready, p)));
        } else if topic == sys::COMMAND_SEND_TEXT_MESSAGE && !data.is_null() {
            let c = unsafe { &*(data as *const sys::SSendTextMessageCommand) };
            let txt = unsafe { CStr::from_ptr(c.text) }
                .to_string_lossy()
                .into_owned();
            TEXT_CMDS.with(|v| v.borrow_mut().push((txt, c.zone)));
        }
        0
    }

    #[test]
    fn callback_wrappers_roundtrip_two_phase_queries_and_commands() {
        LOGS.with(|v| v.borrow_mut().clear());
        START_CMDS.with(|v| v.borrow_mut().clear());
        TEXT_CMDS.with(|v| v.borrow_mut().clear());

        let mut raw: sys::SSkirmishAICallback = unsafe { std::mem::zeroed() };
        raw.Log_log = Some(mock_log);
        raw.Game_getRulesParamFloat = Some(mock_rules_float);
        raw.Game_getRulesParamString = Some(mock_rules_string);
        raw.Map_getHeightMap = Some(mock_height_map);
        raw.Map_getSlopeMap = Some(mock_slope_map);
        raw.getUnitDefs = Some(mock_unit_defs);
        raw.getFeatures = Some(mock_features);
        raw.Engine_handleCommand = Some(mock_handle_cmd);

        let cb = unsafe { Callback::new(3, &raw) };
        assert_eq!(cb.skirmish_ai_id(), 3);
        cb.log("hello\0world");
        assert_eq!(cb.rules_param_float("k", 10.0), 15.0);
        assert_eq!(cb.rules_param_string("k", "").as_deref(), Some("TestName"));
        assert_eq!(cb.height_map(), vec![1.0, 2.0, 3.0]);
        assert_eq!(cb.slope_map(), vec![0.1, 0.2]);
        assert_eq!(cb.unit_defs(), vec![11, 22]);
        assert_eq!(cb.features(), vec![7]);
        assert_eq!(cb.send_start_position(false, [100.0, 20.0, 300.0]), 0);
        assert_eq!(cb.send_text_message("/echo hi", 0), 0);

        LOGS.with(|v| assert_eq!(&*v.borrow(), &["hello world"]));
        START_CMDS.with(|v| assert_eq!(&*v.borrow(), &[(false, [100.0, 20.0, 300.0])]));
        TEXT_CMDS.with(|v| assert_eq!(&*v.borrow(), &[("/echo hi".to_owned(), 0)]));
    }

    #[test]
    fn extended_unit_commands_and_queries_roundtrip() {
        unsafe extern "C" fn mock_econ_cur(_id: c_int, res: c_int) -> f32 {
            if res == 0 { 150.0 } else { 800.0 }
        }
        unsafe extern "C" fn mock_unit_limit(_id: c_int) -> c_int {
            2000
        }
        unsafe extern "C" fn mock_cmd(
            _id: c_int,
            _to: c_int,
            _cid: c_int,
            topic: c_int,
            data: *mut c_void,
        ) -> c_int {
            if topic == sys::COMMAND_SEND_RESOURCES && !data.is_null() {
                let c = unsafe { &mut *(data as *mut sys::SSendResourcesCommand) };
                c.ret_isExecuted = c.amount > 0.0;
            } else if topic == sys::COMMAND_SEND_UNITS && !data.is_null() {
                let c = unsafe { &mut *(data as *mut sys::SSendUnitsCommand) };
                c.ret_sentUnits = c.unitIds_size;
            }
            0
        }

        let mut raw: sys::SSkirmishAICallback = unsafe { std::mem::zeroed() };
        raw.Economy_getCurrent = Some(mock_econ_cur);
        raw.Unit_getLimit = Some(mock_unit_limit);
        raw.Engine_handleCommand = Some(mock_cmd);

        let cb = unsafe { Callback::new(1, &raw) };
        assert_eq!(cb.economy_current(0), 150.0);
        assert_eq!(cb.economy_current(1), 800.0);
        assert_eq!(cb.unit_limit(), 2000);
        assert!(cb.send_resources(0, 50.0, 2));
        assert_eq!(cb.send_units(&[10, 11], 2), 2);
        assert_eq!(cb.unit_move(10, [100.0, 0.0, 200.0], 0, 1000), 0);
        assert_eq!(cb.unit_build(10, 5, [120.0, 0.0, 240.0], 0, 0, 1000), 0);
        assert_eq!(cb.unit_cloak(10, true, 0, 1000), 0);
        assert_eq!(cb.unit_self_destroy(10, 0, 1000), 0);

        // Verify custom_params oversized count guard prevents out-of-bounds write
        unsafe extern "C" fn mock_oversized_params(
            _id: c_int,
            _ud: c_int,
            keys: *mut *const c_char,
            _vals: *mut *const c_char,
        ) -> c_int {
            if keys.is_null() { 50_000 } else { panic!("must not write past MAX_CUSTOM_PARAMS") }
        }
        raw.UnitDef_getCustomParams = Some(mock_oversized_params);
        let cb2 = unsafe { Callback::new(1, &raw) };
        assert!(cb2.unit_def_custom_params(1).is_empty());
    }

    #[test]
    fn unit_queries_succeed_when_minus_one_probe_returns_zero() {
        unsafe extern "C" fn mock_unit_max(_id: c_int) -> c_int {
            10000
        }
        unsafe extern "C" fn mock_team_units(
            _id: c_int,
            out: *mut c_int,
            max_size: c_int,
        ) -> c_int {
            if out.is_null() || max_size <= 0 {
                return 0;
            }
            let src = [42, 77];
            let n = src.len().min(max_size as usize);
            unsafe {
                std::ptr::copy_nonoverlapping(src.as_ptr(), out, n);
            }
            n as c_int
        }
        unsafe extern "C" fn mock_build_opts(
            _id: c_int,
            _ud: c_int,
            out: *mut c_int,
            max_size: c_int,
        ) -> c_int {
            if out.is_null() || max_size <= 0 {
                return 0;
            }
            let src = [3, 9, 12];
            let n = src.len().min(max_size as usize);
            unsafe {
                std::ptr::copy_nonoverlapping(src.as_ptr(), out, n);
            }
            n as c_int
        }

        let mut raw: sys::SSkirmishAICallback = unsafe { std::mem::zeroed() };
        raw.Unit_getMax = Some(mock_unit_max);
        raw.getTeamUnits = Some(mock_team_units);
        raw.getFriendlyUnits = Some(mock_team_units);
        raw.getEnemyUnitsInRadarAndLos = Some(mock_team_units);
        raw.UnitDef_getBuildOptions = Some(mock_build_opts);

        let cb = unsafe { Callback::new(0, &raw) };
        assert_eq!(cb.unit_max(), 10000);
        assert_eq!(cb.team_units(), vec![42, 77]);
        assert_eq!(cb.friendly_units(), vec![42, 77]);
        assert_eq!(cb.enemy_units_in_radar_and_los(), vec![42, 77]);
        assert_eq!(cb.unit_def_build_options(1), vec![3, 9, 12]);
    }

    #[test]
    fn unit_custom_sends_bar_priority_command() {
        use std::sync::Mutex;
        static CAPTURED: Mutex<Option<(c_int, c_int, c_int, c_int, f32)>> = Mutex::new(None);
        unsafe extern "C" fn mock_cmd(
            _id: c_int,
            _to: c_int,
            _cid: c_int,
            topic: c_int,
            data: *mut c_void,
        ) -> c_int {
            if topic == sys::COMMAND_UNIT_CUSTOM {
                let cmd = &*(data as *const sys::SCustomUnitCommand);
                let first = if !cmd.params.is_null() && cmd.params_size > 0 {
                    *cmd.params
                } else {
                    -1.0
                };
                *CAPTURED.lock().unwrap() =
                    Some((topic, cmd.unitId, cmd.cmdId, cmd.params_size, first));
            }
            0
        }
        let mut raw: sys::SSkirmishAICallback = unsafe { std::mem::zeroed() };
        raw.Engine_handleCommand = Some(mock_cmd);
        let cb = unsafe { Callback::new(0, &raw) };
        let mut params = [0.0_f32];
        assert_eq!(cb.unit_custom(42, 34571, &mut params, 0, i32::MAX), 0);
        assert_eq!(
            *CAPTURED.lock().unwrap(),
            Some((sys::COMMAND_UNIT_CUSTOM, 42, 34571, 1, 0.0))
        );
    }
}
