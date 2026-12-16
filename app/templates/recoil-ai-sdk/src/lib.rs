//! Safe Rust wrapper and raw C ABI bindings for the Recoil (`recoil_2026.09.03`) Skirmish AI interface.

pub mod sys;

use std::ffi::{CStr, CString, c_char, c_int, c_short};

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
    pub fn new(skirmish_ai_id: c_int, ptr: *const sys::SSkirmishAICallback) -> Self {
        Self {
            skirmish_ai_id,
            ptr,
        }
    }

    pub fn skirmish_ai_id(&self) -> c_int {
        self.skirmish_ai_id
    }

    /// Borrow the underlying Recoil C callback table.
    pub fn raw(&self) -> Option<&sys::SSkirmishAICallback> {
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
        let count = unsafe { get_feats(self.skirmish_ai_id, std::ptr::null_mut(), -1) };
        if count <= 0 {
            return Vec::new();
        }
        let mut buf = vec![0 as c_int; count as usize];
        let written = unsafe { get_feats(self.skirmish_ai_id, buf.as_mut_ptr(), count) };
        if written <= 0 {
            return Vec::new();
        }
        buf.truncate((written as usize).min(buf.len()));
        buf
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

        let cb = Callback::new(3, &raw);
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
}
