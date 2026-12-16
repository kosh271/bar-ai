//! Raw C ABI bindings for the Recoil engine (`recoil_2026.09.03`) C Skirmish AI interface.
//!
//! Generated from `rts/ExternalAI/Interface/{ELevelOfSupport,AISEvents,AISCommands,SSkirmishAICallback,SSkirmishAILibrary}.h`
//! at pinned Recoil revision `8688dcc2690a8db4e6624dd516ef5da8cf3c5ec8`.

#![allow(non_camel_case_types, non_snake_case, non_upper_case_globals, dead_code)]

use core::ffi::{c_char, c_float, c_int, c_short, c_void};

pub type LevelOfSupport = c_int;

pub const LOS_None: LevelOfSupport = 0;
pub const LOS_Bad: LevelOfSupport = 1;
pub const LOS_Working: LevelOfSupport = 2;
pub const LOS_Compleet: LevelOfSupport = 3;
pub const LOS_Optimal: LevelOfSupport = 4;
pub const LOS_Unknown: LevelOfSupport = 5;

pub const SKIRMISH_AI_PROPERTY_DATA_DIR: &str = "dataDir";
pub const SKIRMISH_AI_PROPERTY_DATA_DIR_COMMON: &str = "dataDirCommon";
pub const SKIRMISH_AI_PROPERTY_SHORT_NAME: &str = "shortName";
pub const SKIRMISH_AI_PROPERTY_VERSION: &str = "version";
pub const SKIRMISH_AI_PROPERTY_NAME: &str = "name";
pub const SKIRMISH_AI_PROPERTY_DESCRIPTION: &str = "description";
pub const SKIRMISH_AI_PROPERTY_URL: &str = "url";
pub const SKIRMISH_AI_PROPERTY_LOAD_SUPPORTED: &str = "loadSupported";
pub const SKIRMISH_AI_PROPERTY_ENGINE_VERSION: &str = "engineVersion";
pub const SKIRMISH_AI_PROPERTY_INTERFACE_SHORT_NAME: &str = "interfaceShortName";
pub const SKIRMISH_AI_PROPERTY_INTERFACE_VERSION: &str = "interfaceVersion";

pub const EVENT_NULL: c_int = 0;
pub const EVENT_INIT: c_int = 1;
pub const EVENT_RELEASE: c_int = 2;
pub const EVENT_UPDATE: c_int = 3;
pub const EVENT_MESSAGE: c_int = 4;
pub const EVENT_UNIT_CREATED: c_int = 5;
pub const EVENT_UNIT_FINISHED: c_int = 6;
pub const EVENT_UNIT_IDLE: c_int = 7;
pub const EVENT_UNIT_MOVE_FAILED: c_int = 8;
pub const EVENT_UNIT_DAMAGED: c_int = 9;
pub const EVENT_UNIT_DESTROYED: c_int = 10;
pub const EVENT_UNIT_GIVEN: c_int = 11;
pub const EVENT_UNIT_CAPTURED: c_int = 12;
pub const EVENT_ENEMY_ENTER_LOS: c_int = 13;
pub const EVENT_ENEMY_LEAVE_LOS: c_int = 14;
pub const EVENT_ENEMY_ENTER_RADAR: c_int = 15;
pub const EVENT_ENEMY_LEAVE_RADAR: c_int = 16;
pub const EVENT_ENEMY_DAMAGED: c_int = 17;
pub const EVENT_ENEMY_DESTROYED: c_int = 18;
pub const EVENT_WEAPON_FIRED: c_int = 19;
pub const EVENT_PLAYER_COMMAND: c_int = 20;
pub const EVENT_SEISMIC_PING: c_int = 21;
pub const EVENT_COMMAND_FINISHED: c_int = 22;
pub const EVENT_LOAD: c_int = 23;
pub const EVENT_SAVE: c_int = 24;
pub const EVENT_ENEMY_CREATED: c_int = 25;
pub const EVENT_ENEMY_FINISHED: c_int = 26;
pub const EVENT_LUA_MESSAGE: c_int = 27;
pub const NUM_EVENTS: c_int = 28;

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SInitEvent {
    pub skirmishAIId: c_int,
    pub callback: *const SSkirmishAICallback,
    pub savedGame: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SReleaseEvent {
    pub reason: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUpdateEvent {
    pub frame: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SMessageEvent {
    pub player: c_int,
    pub message: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SLuaMessageEvent {
    pub inData: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitCreatedEvent {
    pub unit: c_int,
    pub builder: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitFinishedEvent {
    pub unit: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitIdleEvent {
    pub unit: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitMoveFailedEvent {
    pub unit: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitDamagedEvent {
    pub unit: c_int,
    pub attacker: c_int,
    pub damage: c_float,
    pub dir_posF3: *mut c_float,
    pub weaponDefId: c_int,
    pub paralyzer: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitDestroyedEvent {
    pub unit: c_int,
    pub attacker: c_int,
    pub weaponDefID: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitGivenEvent {
    pub unitId: c_int,
    pub oldTeamId: c_int,
    pub newTeamId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnitCapturedEvent {
    pub unitId: c_int,
    pub oldTeamId: c_int,
    pub newTeamId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyEnterLOSEvent {
    pub enemy: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyLeaveLOSEvent {
    pub enemy: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyEnterRadarEvent {
    pub enemy: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyLeaveRadarEvent {
    pub enemy: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyDamagedEvent {
    pub enemy: c_int,
    pub attacker: c_int,
    pub damage: c_float,
    pub dir_posF3: *mut c_float,
    pub weaponDefId: c_int,
    pub paralyzer: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyDestroyedEvent {
    pub enemy: c_int,
    pub attacker: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SWeaponFiredEvent {
    pub unitId: c_int,
    pub weaponDefId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SPlayerCommandEvent {
    pub unitIds: *mut c_int,
    pub unitIds_size: c_int,
    pub commandTopicId: c_int,
    pub playerId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCommandFinishedEvent {
    pub unitId: c_int,
    pub commandId: c_int,
    pub commandTopicId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSeismicPingEvent {
    pub pos_posF3: *mut c_float,
    pub strength: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SLoadEvent {
    pub file: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSaveEvent {
    pub file: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyCreatedEvent {
    pub enemy: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEnemyFinishedEvent {
    pub enemy: c_int,
}

pub const COMMAND_TO_ID_ENGINE: c_int = -1;
pub const UNIT_COMMAND_BUILD_NO_FACING: c_int = -1;
pub const COMMAND_NULL: c_int = 0;
pub const COMMAND_DRAWER_POINT_ADD: c_int = 1;
pub const COMMAND_DRAWER_LINE_ADD: c_int = 2;
pub const COMMAND_DRAWER_POINT_REMOVE: c_int = 3;
pub const COMMAND_SEND_START_POS: c_int = 4;
pub const COMMAND_CHEATS_SET_MY_INCOME_MULTIPLIER: c_int = 5;
pub const COMMAND_SEND_TEXT_MESSAGE: c_int = 6;
pub const COMMAND_SET_LAST_POS_MESSAGE: c_int = 7;
pub const COMMAND_SEND_RESOURCES: c_int = 8;
pub const COMMAND_SEND_UNITS: c_int = 9;
pub const COMMAND_UNUSED_0: c_int = 10;
pub const COMMAND_UNUSED_1: c_int = 11;
pub const COMMAND_GROUP_CREATE: c_int = 12;
pub const COMMAND_GROUP_ERASE: c_int = 13;
pub const COMMAND_GROUP_ADD_UNIT: c_int = 14;
pub const COMMAND_GROUP_REMOVE_UNIT: c_int = 15;
pub const COMMAND_PATH_INIT: c_int = 16;
pub const COMMAND_PATH_GET_APPROXIMATE_LENGTH: c_int = 17;
pub const COMMAND_PATH_GET_NEXT_WAYPOINT: c_int = 18;
pub const COMMAND_PATH_FREE: c_int = 19;
pub const COMMAND_CHEATS_GIVE_ME_RESOURCE: c_int = 20;
pub const COMMAND_CALL_LUA_RULES: c_int = 21;
pub const COMMAND_DRAWER_ADD_NOTIFICATION: c_int = 22;
pub const COMMAND_DRAWER_DRAW_UNIT: c_int = 23;
pub const COMMAND_DRAWER_PATH_START: c_int = 24;
pub const COMMAND_DRAWER_PATH_FINISH: c_int = 25;
pub const COMMAND_DRAWER_PATH_DRAW_LINE: c_int = 26;
pub const COMMAND_DRAWER_PATH_DRAW_LINE_AND_ICON: c_int = 27;
pub const COMMAND_DRAWER_PATH_DRAW_ICON_AT_LAST_POS: c_int = 28;
pub const COMMAND_DRAWER_PATH_BREAK: c_int = 29;
pub const COMMAND_DRAWER_PATH_RESTART: c_int = 30;
pub const COMMAND_DRAWER_FIGURE_CREATE_SPLINE: c_int = 31;
pub const COMMAND_DRAWER_FIGURE_CREATE_LINE: c_int = 32;
pub const COMMAND_DRAWER_FIGURE_SET_COLOR: c_int = 33;
pub const COMMAND_DRAWER_FIGURE_DELETE: c_int = 34;
pub const COMMAND_UNIT_BUILD: c_int = 35;
pub const COMMAND_UNIT_STOP: c_int = 36;
pub const COMMAND_UNIT_WAIT: c_int = 37;
pub const COMMAND_UNIT_WAIT_TIME: c_int = 38;
pub const COMMAND_UNIT_WAIT_DEATH: c_int = 39;
pub const COMMAND_UNIT_WAIT_SQUAD: c_int = 40;
pub const COMMAND_UNIT_WAIT_GATHER: c_int = 41;
pub const COMMAND_UNIT_MOVE: c_int = 42;
pub const COMMAND_UNIT_PATROL: c_int = 43;
pub const COMMAND_UNIT_FIGHT: c_int = 44;
pub const COMMAND_UNIT_ATTACK: c_int = 45;
pub const COMMAND_UNIT_ATTACK_AREA: c_int = 46;
pub const COMMAND_UNIT_GUARD: c_int = 47;
pub const COMMAND_UNIT_GROUP_ADD: c_int = 49;
pub const COMMAND_UNIT_GROUP_CLEAR: c_int = 50;
pub const COMMAND_UNIT_REPAIR: c_int = 51;
pub const COMMAND_UNIT_SET_FIRE_STATE: c_int = 52;
pub const COMMAND_UNIT_SET_MOVE_STATE: c_int = 53;
pub const COMMAND_UNIT_SET_BASE: c_int = 54;
pub const COMMAND_UNIT_SELF_DESTROY: c_int = 55;
pub const COMMAND_UNIT_SET_WANTED_MAX_SPEED: c_int = 56;
pub const COMMAND_UNIT_LOAD_UNITS: c_int = 57;
pub const COMMAND_UNIT_LOAD_UNITS_AREA: c_int = 58;
pub const COMMAND_UNIT_LOAD_ONTO: c_int = 59;
pub const COMMAND_UNIT_UNLOAD_UNITS_AREA: c_int = 60;
pub const COMMAND_UNIT_UNLOAD_UNIT: c_int = 61;
pub const COMMAND_UNIT_SET_ON_OFF: c_int = 62;
pub const COMMAND_UNIT_RECLAIM_UNIT: c_int = 63;
pub const COMMAND_UNIT_RECLAIM_AREA: c_int = 64;
pub const COMMAND_UNIT_CLOAK: c_int = 65;
pub const COMMAND_UNIT_STOCKPILE: c_int = 66;
pub const COMMAND_UNIT_D_GUN: c_int = 67;
pub const COMMAND_UNIT_D_GUN_POS: c_int = 68;
pub const COMMAND_UNIT_RESTORE_AREA: c_int = 69;
pub const COMMAND_UNIT_SET_REPEAT: c_int = 70;
pub const COMMAND_UNIT_SET_TRAJECTORY: c_int = 71;
pub const COMMAND_UNIT_RESURRECT: c_int = 72;
pub const COMMAND_UNIT_RESURRECT_AREA: c_int = 73;
pub const COMMAND_UNIT_CAPTURE: c_int = 74;
pub const COMMAND_UNIT_CAPTURE_AREA: c_int = 75;
pub const COMMAND_UNIT_SET_AUTO_REPAIR_LEVEL: c_int = 76;
pub const COMMAND_UNIT_SET_IDLE_MODE: c_int = 77;
pub const COMMAND_UNIT_CUSTOM: c_int = 78;
pub const COMMAND_CHEATS_GIVE_ME_NEW_UNIT: c_int = 79;
pub const COMMAND_TRACE_RAY: c_int = 80;
pub const COMMAND_PAUSE: c_int = 81;
pub const COMMAND_UNIT_RECLAIM_FEATURE: c_int = 82;
pub const COMMAND_DEBUG_DRAWER_GRAPH_SET_POS: c_int = 83;
pub const COMMAND_DEBUG_DRAWER_GRAPH_SET_SIZE: c_int = 84;
pub const COMMAND_DEBUG_DRAWER_GRAPH_LINE_ADD_POINT: c_int = 85;
pub const COMMAND_DEBUG_DRAWER_GRAPH_LINE_DELETE_POINTS: c_int = 86;
pub const COMMAND_DEBUG_DRAWER_GRAPH_LINE_SET_COLOR: c_int = 87;
pub const COMMAND_DEBUG_DRAWER_GRAPH_LINE_SET_LABEL: c_int = 88;
pub const COMMAND_DEBUG_DRAWER_OVERLAYTEXTURE_ADD: c_int = 89;
pub const COMMAND_DEBUG_DRAWER_OVERLAYTEXTURE_UPDATE: c_int = 90;
pub const COMMAND_DEBUG_DRAWER_OVERLAYTEXTURE_DELETE: c_int = 91;
pub const COMMAND_DEBUG_DRAWER_OVERLAYTEXTURE_SET_POS: c_int = 92;
pub const COMMAND_DEBUG_DRAWER_OVERLAYTEXTURE_SET_SIZE: c_int = 93;
pub const COMMAND_DEBUG_DRAWER_OVERLAYTEXTURE_SET_LABEL: c_int = 94;
pub const COMMAND_TRACE_RAY_FEATURE: c_int = 95;
pub const COMMAND_CALL_LUA_UI: c_int = 96;
pub const UNIT_COMMAND_OPTION_INTERNAL_ORDER: c_int = 1 << 3;
pub const UNIT_COMMAND_OPTION_RIGHT_MOUSE_KEY: c_int = 1 << 4;
pub const UNIT_COMMAND_OPTION_SHIFT_KEY: c_int = 1 << 5;
pub const UNIT_COMMAND_OPTION_CONTROL_KEY: c_int = 1 << 6;
pub const UNIT_COMMAND_OPTION_ALT_KEY: c_int = 1 << 7;
pub const NUM_CMD_TOPICS: c_int = 97;

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetMyIncomeMultiplierCheatCommand {
    pub factor: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGiveMeResourceCheatCommand {
    pub resourceId: c_int,
    pub amount: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGiveMeNewUnitCheatCommand {
    pub unitDefId: c_int,
    pub pos_posF3: *mut c_float,
    pub ret_newUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSendTextMessageCommand {
    pub text: *const c_char,
    pub zone: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetLastPosMessageCommand {
    pub pos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSendResourcesCommand {
    pub resourceId: c_int,
    pub amount: c_float,
    pub receivingTeamId: c_int,
    pub ret_isExecuted: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSendUnitsCommand {
    pub unitIds: *mut c_int,
    pub unitIds_size: c_int,
    pub receivingTeamId: c_int,
    pub ret_sentUnits: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCreateGroupCommand {
    pub ret_groupId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SEraseGroupCommand {
    pub groupId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SInitPathCommand {
    pub start_posF3: *mut c_float,
    pub end_posF3: *mut c_float,
    pub pathType: c_int,
    pub goalRadius: c_float,
    pub ret_pathId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGetApproximateLengthPathCommand {
    pub start_posF3: *mut c_float,
    pub end_posF3: *mut c_float,
    pub pathType: c_int,
    pub goalRadius: c_float,
    pub ret_approximatePathLength: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGetNextWaypointPathCommand {
    pub pathId: c_int,
    pub ret_nextWaypoint_posF3_out: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SFreePathCommand {
    pub pathId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCallLuaRulesCommand {
    pub inData: *const c_char,
    pub inSize: c_int,
    pub ret_outData: *mut c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCallLuaUICommand {
    pub inData: *const c_char,
    pub inSize: c_int,
    pub ret_outData: *mut c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSendStartPosCommand {
    pub ready: bool,
    pub pos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAddNotificationDrawerCommand {
    pub pos_posF3: *mut c_float,
    pub color_colorS3: *mut c_short,
    pub alpha: c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAddPointDrawCommand {
    pub pos_posF3: *mut c_float,
    pub label: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SRemovePointDrawCommand {
    pub pos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAddLineDrawCommand {
    pub posFrom_posF3: *mut c_float,
    pub posTo_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SStartPathDrawerCommand {
    pub pos_posF3: *mut c_float,
    pub color_colorS3: *mut c_short,
    pub alpha: c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SFinishPathDrawerCommand {
    pub iAmUseless: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDrawLinePathDrawerCommand {
    pub endPos_posF3: *mut c_float,
    pub color_colorS3: *mut c_short,
    pub alpha: c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDrawLineAndIconPathDrawerCommand {
    pub cmdId: c_int,
    pub endPos_posF3: *mut c_float,
    pub color_colorS3: *mut c_short,
    pub alpha: c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDrawIconAtLastPosPathDrawerCommand {
    pub cmdId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SBreakPathDrawerCommand {
    pub endPos_posF3: *mut c_float,
    pub color_colorS3: *mut c_short,
    pub alpha: c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SRestartPathDrawerCommand {
    pub sameColor: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCreateSplineFigureDrawerCommand {
    pub pos1_posF3: *mut c_float,
    pub pos2_posF3: *mut c_float,
    pub pos3_posF3: *mut c_float,
    pub pos4_posF3: *mut c_float,
    pub width: c_float,
    pub arrow: bool,
    pub lifeTime: c_int,
    pub figureGroupId: c_int,
    pub ret_newFigureGroupId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCreateLineFigureDrawerCommand {
    pub pos1_posF3: *mut c_float,
    pub pos2_posF3: *mut c_float,
    pub width: c_float,
    pub arrow: bool,
    pub lifeTime: c_int,
    pub figureGroupId: c_int,
    pub ret_newFigureGroupId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetColorFigureDrawerCommand {
    pub figureGroupId: c_int,
    pub color_colorS3: *mut c_short,
    pub alpha: c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDeleteFigureDrawerCommand {
    pub figureGroupId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDrawUnitDrawerCommand {
    pub toDrawUnitDefId: c_int,
    pub pos_posF3: *mut c_float,
    pub rotation: c_float,
    pub lifeTime: c_int,
    pub teamId: c_int,
    pub transparent: bool,
    pub drawBorder: bool,
    pub facing: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SBuildUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toBuildUnitDefId: c_int,
    pub buildPos_posF3: *mut c_float,
    pub facing: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SStopUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SWaitUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct STimeWaitUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub time: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDeathWaitUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toDieUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSquadWaitUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub numUnits: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGatherWaitUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SMoveUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toPos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SPatrolUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toPos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SFightUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toPos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAttackUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toAttackUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAttackAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toAttackPos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGuardUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toGuardUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGroupAddUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toGroupId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SGroupClearUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SRepairUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toRepairUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetFireStateUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub fireState: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetMoveStateUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub moveState: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetBaseUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub basePos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSelfDestroyUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SLoadUnitsUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toLoadUnitIds: *mut c_int,
    pub toLoadUnitIds_size: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SLoadUnitsAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub pos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SLoadOntoUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub transporterUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnloadUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toPos_posF3: *mut c_float,
    pub toUnloadUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUnloadUnitsAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toPos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetOnOffUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub on: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SReclaimUnitUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toReclaimUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SReclaimFeatureUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toReclaimFeatureId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SReclaimAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub pos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCloakUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub cloak: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SStockpileUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDGunUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toAttackUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDGunPosUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub pos_posF3: *mut c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SRestoreAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub pos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetRepeatUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub repeat: bool,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetTrajectoryUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub trajectory: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SResurrectUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toResurrectFeatureId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SResurrectAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub pos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCaptureUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub toCaptureUnitId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCaptureAreaUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub pos_posF3: *mut c_float,
    pub radius: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetAutoRepairLevelUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub autoRepairLevel: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetIdleModeUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub idleMode: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SCustomUnitCommand {
    pub unitId: c_int,
    pub groupId: c_int,
    pub options: c_short,
    pub timeOut: c_int,
    pub cmdId: c_int,
    pub params: *mut c_float,
    pub params_size: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct STraceRayCommand {
    pub rayPos_posF3: *mut c_float,
    pub rayDir_posF3: *mut c_float,
    pub rayLen: c_float,
    pub srcUnitId: c_int,
    pub ret_hitUnitId: c_int,
    pub flags: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SFeatureTraceRayCommand {
    pub rayPos_posF3: *mut c_float,
    pub rayDir_posF3: *mut c_float,
    pub rayLen: c_float,
    pub srcUnitId: c_int,
    pub ret_hitFeatureId: c_int,
    pub flags: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SPauseCommand {
    pub enable: bool,
    pub reason: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetPositionGraphDrawerDebugCommand {
    pub x: c_float,
    pub y: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetSizeGraphDrawerDebugCommand {
    pub w: c_float,
    pub h: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAddPointLineGraphDrawerDebugCommand {
    pub lineId: c_int,
    pub x: c_float,
    pub y: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDeletePointsLineGraphDrawerDebugCommand {
    pub lineId: c_int,
    pub numPoints: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetColorLineGraphDrawerDebugCommand {
    pub lineId: c_int,
    pub color_colorS3: *mut c_short,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetLabelLineGraphDrawerDebugCommand {
    pub lineId: c_int,
    pub label: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SAddOverlayTextureDrawerDebugCommand {
    pub ret_overlayTextureId: c_int,
    pub texData: *const c_float,
    pub w: c_int,
    pub h: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SUpdateOverlayTextureDrawerDebugCommand {
    pub overlayTextureId: c_int,
    pub texData: *const c_float,
    pub x: c_int,
    pub y: c_int,
    pub w: c_int,
    pub h: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SDeleteOverlayTextureDrawerDebugCommand {
    pub overlayTextureId: c_int,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetPositionOverlayTextureDrawerDebugCommand {
    pub overlayTextureId: c_int,
    pub x: c_float,
    pub y: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetSizeOverlayTextureDrawerDebugCommand {
    pub overlayTextureId: c_int,
    pub w: c_float,
    pub h: c_float,
}

#[repr(C)]
#[derive(Copy, Clone, Debug)]
pub struct SSetLabelOverlayTextureDrawerDebugCommand {
    pub overlayTextureId: c_int,
    pub label: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
pub struct SSkirmishAICallback {
    pub Engine_handleCommand: Option<unsafe extern "C" fn(skirmishAIId: c_int, toId: c_int, commandId: c_int, commandTopic: c_int, commandData: *mut c_void) -> c_int>,
    pub Engine_executeCommand: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, groupId: c_int, commandData: *mut c_void) -> c_int>,
    pub Engine_Version_getMajor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getMinor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getPatchset: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getCommits: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getHash: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getBranch: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getAdditional: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getBuildTime: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_isRelease: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Engine_Version_getNormal: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getSync: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Engine_Version_getFull: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub getNumTeams: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub getNumSkirmishAIs: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub getMaxSkirmishAIs: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub SkirmishAI_getTeamId: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub SkirmishAI_Info_getSize: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub SkirmishAI_Info_getKey: Option<unsafe extern "C" fn(skirmishAIId: c_int, infoIndex: c_int) -> *const c_char>,
    pub SkirmishAI_Info_getValue: Option<unsafe extern "C" fn(skirmishAIId: c_int, infoIndex: c_int) -> *const c_char>,
    pub SkirmishAI_Info_getDescription: Option<unsafe extern "C" fn(skirmishAIId: c_int, infoIndex: c_int) -> *const c_char>,
    pub SkirmishAI_Info_getValueByKey: Option<unsafe extern "C" fn(skirmishAIId: c_int, key: *const c_char) -> *const c_char>,
    pub SkirmishAI_OptionValues_getSize: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub SkirmishAI_OptionValues_getKey: Option<unsafe extern "C" fn(skirmishAIId: c_int, optionIndex: c_int) -> *const c_char>,
    pub SkirmishAI_OptionValues_getValue: Option<unsafe extern "C" fn(skirmishAIId: c_int, optionIndex: c_int) -> *const c_char>,
    pub SkirmishAI_OptionValues_getValueByKey: Option<unsafe extern "C" fn(skirmishAIId: c_int, key: *const c_char) -> *const c_char>,
    pub Log_log: Option<unsafe extern "C" fn(skirmishAIId: c_int, msg: *const c_char)>,
    pub Log_exception: Option<unsafe extern "C" fn(skirmishAIId: c_int, msg: *const c_char, severety: c_int, die: bool)>,
    pub DataDirs_getPathSeparator: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_char>,
    pub DataDirs_getConfigDir: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub DataDirs_getWriteableDir: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub DataDirs_locatePath: Option<unsafe extern "C" fn(skirmishAIId: c_int, path: *mut c_char, path_sizeMax: c_int, relPath: *const c_char, writeable: bool, create: bool, dir: bool, common: bool) -> bool>,
    pub DataDirs_Roots_getSize: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub DataDirs_Roots_getDir: Option<unsafe extern "C" fn(skirmishAIId: c_int, path: *mut c_char, path_sizeMax: c_int, dirIndex: c_int) -> bool>,
    pub DataDirs_Roots_locatePath: Option<unsafe extern "C" fn(skirmishAIId: c_int, path: *mut c_char, path_sizeMax: c_int, relPath: *const c_char, writeable: bool, create: bool, dir: bool) -> bool>,
    pub Game_getCurrentFrame: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Game_getAiInterfaceVersion: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Game_getMyTeam: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Game_getMyAllyTeam: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Game_getPlayerTeam: Option<unsafe extern "C" fn(skirmishAIId: c_int, playerId: c_int) -> c_int>,
    pub Game_getTeams: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Game_getTeamSide: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int) -> *const c_char>,
    pub Game_getTeamColor: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, return_colorS3_out: *mut c_short)>,
    pub Game_getTeamIncomeMultiplier: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int) -> c_float>,
    pub Game_getTeamAllyTeam: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int) -> c_int>,
    pub Game_getTeamResourceCurrent: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceIncome: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceUsage: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceStorage: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourcePull: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceShare: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceSent: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceReceived: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_getTeamResourceExcess: Option<unsafe extern "C" fn(skirmishAIId: c_int, otherTeamId: c_int, resourceId: c_int) -> c_float>,
    pub Game_isAllied: Option<unsafe extern "C" fn(skirmishAIId: c_int, firstAllyTeamId: c_int, secondAllyTeamId: c_int) -> bool>,
    pub Game_isDebugModeEnabled: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Game_getMode: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Game_isPaused: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Game_getSpeedFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Game_getSetupScript: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Game_getCategoryFlag: Option<unsafe extern "C" fn(skirmishAIId: c_int, categoryName: *const c_char) -> c_int>,
    pub Game_getCategoriesFlag: Option<unsafe extern "C" fn(skirmishAIId: c_int, categoryNames: *const c_char) -> c_int>,
    pub Game_getCategoryName: Option<unsafe extern "C" fn(skirmishAIId: c_int, categoryFlag: c_int, name: *mut c_char, name_sizeMax: c_int)>,
    pub Game_getRulesParamFloat: Option<unsafe extern "C" fn(skirmishAIId: c_int, gameRulesParamName: *const c_char, defaultValue: c_float) -> c_float>,
    pub Game_getRulesParamString: Option<unsafe extern "C" fn(skirmishAIId: c_int, gameRulesParamName: *const c_char, defaultValue: *const c_char) -> *const c_char>,
    pub Cheats_isEnabled: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Cheats_setEnabled: Option<unsafe extern "C" fn(skirmishAIId: c_int, enable: bool) -> bool>,
    pub Cheats_setEventsEnabled: Option<unsafe extern "C" fn(skirmishAIId: c_int, enabled: bool) -> bool>,
    pub Cheats_isOnlyPassive: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub getResources: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub getResourceByName: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceName: *const c_char) -> c_int>,
    pub Resource_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> *const c_char>,
    pub Resource_getOptimum: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getCurrent: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getIncome: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getUsage: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getStorage: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getPull: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getShare: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getSent: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getReceived: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Economy_getExcess: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub File_getSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, fileName: *const c_char) -> c_int>,
    pub File_getContent: Option<unsafe extern "C" fn(skirmishAIId: c_int, fileName: *const c_char, buffer: *mut c_void, bufferLen: c_int) -> bool>,
    pub getUnitDefs: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefIds: *mut c_int, unitDefIds_sizeMax: c_int) -> c_int>,
    pub getUnitDefByName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitName: *const c_char) -> c_int>,
    pub UnitDef_getHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> *const c_char>,
    pub UnitDef_getHumanName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> *const c_char>,
    pub UnitDef_getUpkeep: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getResourceMake: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getMakesResource: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getCost: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getExtractsResource: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getResourceExtractorRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getWindResourceGenerator: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getTidalResourceGenerator: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getStorage: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, resourceId: c_int) -> c_float>,
    pub UnitDef_getBuildTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getAutoHeal: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getIdleAutoHeal: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getIdleTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getPower: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getHealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getCategory: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getTurnRate: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isTurnInPlace: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getTurnInPlaceDistance: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getTurnInPlaceSpeedLimit: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isUpright: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isCollide: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getLosRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getAirLosRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getLosHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getRadarRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getSonarRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getJammerRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getSonarJamRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getSeismicRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getSeismicSignature: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isStealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isSonarStealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isBuildRange3D: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getBuildDistance: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getBuildSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getReclaimSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getRepairSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxRepairSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getResurrectSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getCaptureSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getTerraformSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getUpDirSmoothing: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMass: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isPushResistant: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isStrafeToAttack: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getMinCollisionSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getSlideTolerance: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxHeightDif: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMinWaterDepth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getWaterline: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxWaterDepth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getArmoredMultiple: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getArmorType: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_FlankingBonus_getMode: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_FlankingBonus_getDir: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, return_posF3_out: *mut c_float)>,
    pub UnitDef_FlankingBonus_getMax: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_FlankingBonus_getMin: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_FlankingBonus_getMobilityAdd: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxWeaponRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getTooltip: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> *const c_char>,
    pub UnitDef_getWreckName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> *const c_char>,
    pub UnitDef_getDeathExplosion: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getSelfDExplosion: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getCategoryString: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> *const c_char>,
    pub UnitDef_isAbleToSelfD: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getSelfDCountdown: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_isAbleToSubmerge: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToFly: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToMove: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToHover: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isFloater: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isBuilder: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isActivateWhenBuilt: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isOnOffable: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isFullHealthFactory: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isFactoryHeadingTakeoff: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isReclaimable: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isCapturable: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToRestore: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToRepair: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToSelfRepair: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToReclaim: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToAttack: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToPatrol: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToFight: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToGuard: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToAssist: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAssistable: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToRepeat: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToFireControl: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getFireState: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getMoveState: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getWingDrag: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getWingAngle: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getFrontToSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getSpeedToFront: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMyGravity: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxBank: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxPitch: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getTurnRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getWantedHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getVerticalSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isHoverAttack: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAirStrafe: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getDlHoverFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxAcceleration: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxDeceleration: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxAileron: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxElevator: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMaxRudder: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getYardMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, facing: c_int, yardMap: *mut c_short, yardMap_sizeMax: c_int) -> c_int>,
    pub UnitDef_getXSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getZSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getLoadingRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getUnloadSpread: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getTransportCapacity: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getTransportSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getMinTransportSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_isAirBase: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isFirePlatform: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getTransportMass: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getMinTransportMass: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isHoldSteady: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isReleaseHeld: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isNotTransportable: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isTransportByEnemy: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getTransportUnloadMethod: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getFallSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getUnitFallSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isAbleToCloak: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isStartCloaked: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getCloakCost: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getCloakCostMoving: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getDecloakDistance: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isDecloakSpherical: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isDecloakOnFire: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToKamikaze: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getKamikazeDist: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_isTargetingFacility: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_canManualFire: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isNeedGeo: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isFeature: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isHideDamage: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isShowPlayerName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToResurrect: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isAbleToCapture: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getHighTrajectoryType: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getNoChaseCategory: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_isAbleToDropFlare: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getFlareReloadTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getFlareEfficiency: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getFlareDelay: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_getFlareDropVector: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, return_posF3_out: *mut c_float)>,
    pub UnitDef_getFlareTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getFlareSalvoSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getFlareSalvoDelay: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_isAbleToLoopbackAttack: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_isLevelGround: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getMaxThisUnit: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getDecoyDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_isDontLand: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_getShieldDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getStockpileDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_getBuildOptions: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, unitDefIds: *mut c_int, unitDefIds_sizeMax: c_int) -> c_int>,
    pub UnitDef_getCustomParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, keys: *mut *const c_char, values: *mut *const c_char) -> c_int>,
    pub UnitDef_isMoveDataAvailable: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_MoveData_getXSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_MoveData_getZSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_MoveData_getDepth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_MoveData_getMaxSlope: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_MoveData_getSlopeMod: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_MoveData_getDepthMod: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, height: c_float) -> c_float>,
    pub UnitDef_MoveData_getPathType: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_MoveData_getCrushStrength: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_float>,
    pub UnitDef_MoveData_getSpeedModClass: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_MoveData_getTerrainClass: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_MoveData_getFollowGround: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_MoveData_isSubMarine: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> bool>,
    pub UnitDef_MoveData_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> *const c_char>,
    pub UnitDef_getWeaponMounts: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int) -> c_int>,
    pub UnitDef_WeaponMount_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int) -> *const c_char>,
    pub UnitDef_WeaponMount_getWeaponDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int) -> c_int>,
    pub UnitDef_WeaponMount_getSlavedTo: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int) -> c_int>,
    pub UnitDef_WeaponMount_getMainDir: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int, return_posF3_out: *mut c_float)>,
    pub UnitDef_WeaponMount_getMaxAngleDif: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int) -> c_float>,
    pub UnitDef_WeaponMount_getBadTargetCategory: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int) -> c_int>,
    pub UnitDef_WeaponMount_getOnlyTargetCategory: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, weaponMountId: c_int) -> c_int>,
    pub Unit_getLimit: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Unit_getMax: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub getEnemyUnits: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getEnemyUnitsIn: Option<unsafe extern "C" fn(skirmishAIId: c_int, pos_posF3: *mut c_float, radius: c_float, spherical: bool, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getEnemyUnitsInRadarAndLos: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getFriendlyUnits: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getFriendlyUnitsIn: Option<unsafe extern "C" fn(skirmishAIId: c_int, pos_posF3: *mut c_float, radius: c_float, spherical: bool, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getNeutralUnits: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getNeutralUnitsIn: Option<unsafe extern "C" fn(skirmishAIId: c_int, pos_posF3: *mut c_float, radius: c_float, spherical: bool, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getTeamUnits: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub getSelectedUnits: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitIds: *mut c_int, unitIds_sizeMax: c_int) -> c_int>,
    pub Unit_getDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getRulesParamFloat: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, unitRulesParamName: *const c_char, defaultValue: c_float) -> c_float>,
    pub Unit_getRulesParamString: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, unitRulesParamName: *const c_char, defaultValue: *const c_char) -> *const c_char>,
    pub Unit_getTeam: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getAllyTeam: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getStockpile: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getStockpileQueued: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getMaxSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getMaxRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getMaxHealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getExperience: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getGroup: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getCurrentCommands: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_CurrentCommand_getType: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_CurrentCommand_getId: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, commandId: c_int) -> c_int>,
    pub Unit_CurrentCommand_getOptions: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, commandId: c_int) -> c_short>,
    pub Unit_CurrentCommand_getTag: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, commandId: c_int) -> c_int>,
    pub Unit_CurrentCommand_getTimeOut: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, commandId: c_int) -> c_int>,
    pub Unit_CurrentCommand_getParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, commandId: c_int, params: *mut c_float, params_sizeMax: c_int) -> c_int>,
    pub Unit_getSupportedCommands: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_SupportedCommand_getId: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, supportedCommandId: c_int) -> c_int>,
    pub Unit_SupportedCommand_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, supportedCommandId: c_int) -> *const c_char>,
    pub Unit_SupportedCommand_getToolTip: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, supportedCommandId: c_int) -> *const c_char>,
    pub Unit_SupportedCommand_isShowUnique: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, supportedCommandId: c_int) -> bool>,
    pub Unit_SupportedCommand_isDisabled: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, supportedCommandId: c_int) -> bool>,
    pub Unit_SupportedCommand_getParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, supportedCommandId: c_int, params: *mut *const c_char, params_sizeMax: c_int) -> c_int>,
    pub Unit_getHealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getParalyzeDamage: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getCaptureProgress: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getBuildProgress: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getPower: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_float>,
    pub Unit_getResourceUse: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, resourceId: c_int) -> c_float>,
    pub Unit_getResourceMake: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, resourceId: c_int) -> c_float>,
    pub Unit_getPos: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, return_posF3_out: *mut c_float)>,
    pub Unit_getVel: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, return_posF3_out: *mut c_float)>,
    pub Unit_isActivated: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> bool>,
    pub Unit_isBeingBuilt: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> bool>,
    pub Unit_isCloaked: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> bool>,
    pub Unit_isParalyzed: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> bool>,
    pub Unit_isNeutral: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> bool>,
    pub Unit_getBuildingFacing: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getLastUserOrderFrame: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getWeapons: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int) -> c_int>,
    pub Unit_getWeapon: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponMountId: c_int) -> c_int>,
    pub Team_hasAIController: Option<unsafe extern "C" fn(skirmishAIId: c_int, teamId: c_int) -> bool>,
    pub getEnemyTeams: Option<unsafe extern "C" fn(skirmishAIId: c_int, teamIds: *mut c_int, teamIds_sizeMax: c_int) -> c_int>,
    pub getAlliedTeams: Option<unsafe extern "C" fn(skirmishAIId: c_int, teamIds: *mut c_int, teamIds_sizeMax: c_int) -> c_int>,
    pub Team_getRulesParamFloat: Option<unsafe extern "C" fn(skirmishAIId: c_int, teamId: c_int, teamRulesParamName: *const c_char, defaultValue: c_float) -> c_float>,
    pub Team_getRulesParamString: Option<unsafe extern "C" fn(skirmishAIId: c_int, teamId: c_int, teamRulesParamName: *const c_char, defaultValue: *const c_char) -> *const c_char>,
    pub getGroups: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupIds: *mut c_int, groupIds_sizeMax: c_int) -> c_int>,
    pub Group_getSupportedCommands: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int) -> c_int>,
    pub Group_SupportedCommand_getId: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, supportedCommandId: c_int) -> c_int>,
    pub Group_SupportedCommand_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, supportedCommandId: c_int) -> *const c_char>,
    pub Group_SupportedCommand_getToolTip: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, supportedCommandId: c_int) -> *const c_char>,
    pub Group_SupportedCommand_isShowUnique: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, supportedCommandId: c_int) -> bool>,
    pub Group_SupportedCommand_isDisabled: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, supportedCommandId: c_int) -> bool>,
    pub Group_SupportedCommand_getParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, supportedCommandId: c_int, params: *mut *const c_char, params_sizeMax: c_int) -> c_int>,
    pub Group_OrderPreview_getId: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int) -> c_int>,
    pub Group_OrderPreview_getOptions: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int) -> c_short>,
    pub Group_OrderPreview_getTag: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int) -> c_int>,
    pub Group_OrderPreview_getTimeOut: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int) -> c_int>,
    pub Group_OrderPreview_getParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int, params: *mut c_float, params_sizeMax: c_int) -> c_int>,
    pub Group_isSelected: Option<unsafe extern "C" fn(skirmishAIId: c_int, groupId: c_int) -> bool>,
    pub Mod_getFileName: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Mod_getHash: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getHumanName: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Mod_getShortName: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Mod_getVersion: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Mod_getMutator: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Mod_getDescription: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Mod_getConstructionDecay: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Mod_getConstructionDecayTime: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getConstructionDecaySpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getMultiReclaim: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getReclaimMethod: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getReclaimUnitMethod: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getReclaimUnitEnergyCostFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getReclaimUnitEfficiency: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getReclaimFeatureEnergyCostFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getReclaimAllowEnemies: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Mod_getReclaimAllowAllies: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Mod_getRepairEnergyCostFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getResurrectEnergyCostFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getCaptureEnergyCostFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Mod_getTransportGround: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getTransportHover: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getTransportShip: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getTransportAir: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getFireAtKilled: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getFireAtCrashing: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getFlankingBonusModeDefault: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getLosMipLevel: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getAirMipLevel: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getRadarMipLevel: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Mod_getRequireSonarUnderWater: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Map_getChecksum: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Map_getStartPos: Option<unsafe extern "C" fn(skirmishAIId: c_int, return_posF3_out: *mut c_float)>,
    pub Map_getMousePos: Option<unsafe extern "C" fn(skirmishAIId: c_int, return_posF3_out: *mut c_float)>,
    pub Map_isPosInCamera: Option<unsafe extern "C" fn(skirmishAIId: c_int, pos_posF3: *mut c_float, radius: c_float) -> bool>,
    pub Map_getWidth: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Map_getHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Map_getHeightMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, heights: *mut c_float, heights_sizeMax: c_int) -> c_int>,
    pub Map_getCornersHeightMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, cornerHeights: *mut c_float, cornerHeights_sizeMax: c_int) -> c_int>,
    pub Map_getMinHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getMaxHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getSlopeMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, slopes: *mut c_float, slopes_sizeMax: c_int) -> c_int>,
    pub Map_getLosMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, losValues: *mut c_int, losValues_sizeMax: c_int) -> c_int>,
    pub Map_getAirLosMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, airLosValues: *mut c_int, airLosValues_sizeMax: c_int) -> c_int>,
    pub Map_getRadarMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, radarValues: *mut c_int, radarValues_sizeMax: c_int) -> c_int>,
    pub Map_getSonarMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, sonarValues: *mut c_int, sonarValues_sizeMax: c_int) -> c_int>,
    pub Map_getSeismicMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, seismicValues: *mut c_int, seismicValues_sizeMax: c_int) -> c_int>,
    pub Map_getJammerMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, jammerValues: *mut c_int, jammerValues_sizeMax: c_int) -> c_int>,
    pub Map_getSonarJammerMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, sonarJammerValues: *mut c_int, sonarJammerValues_sizeMax: c_int) -> c_int>,
    pub Map_getResourceMapRaw: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int, resources: *mut c_short, resources_sizeMax: c_int) -> c_int>,
    pub Map_getResourceMapSpotsPositions: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int, spots_AposF3: *mut c_float, spots_AposF3_sizeMax: c_int) -> c_int>,
    pub Map_getResourceMapSpotsAverageIncome: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Map_getResourceMapSpotsNearest: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int, pos_posF3: *mut c_float, return_posF3_out: *mut c_float)>,
    pub Map_getHash: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub Map_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Map_getHumanName: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> *const c_char>,
    pub Map_getElevationAt: Option<unsafe extern "C" fn(skirmishAIId: c_int, x: c_float, z: c_float) -> c_float>,
    pub Map_getMaxResource: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Map_getExtractorRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, resourceId: c_int) -> c_float>,
    pub Map_getMinWind: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getMaxWind: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getCurWind: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getTidalStrength: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getGravity: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getWaterDamage: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_isDeformable: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
    pub Map_getHardness: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_float>,
    pub Map_getHardnessModMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, hardMods: *mut c_float, hardMods_sizeMax: c_int) -> c_int>,
    pub Map_getSpeedModMap: Option<unsafe extern "C" fn(skirmishAIId: c_int, speedModClass: c_int, speedMods: *mut c_float, speedMods_sizeMax: c_int) -> c_int>,
    pub Map_getPoints: Option<unsafe extern "C" fn(skirmishAIId: c_int, includeAllies: bool) -> c_int>,
    pub Map_Point_getPosition: Option<unsafe extern "C" fn(skirmishAIId: c_int, pointId: c_int, return_posF3_out: *mut c_float)>,
    pub Map_Point_getColor: Option<unsafe extern "C" fn(skirmishAIId: c_int, pointId: c_int, return_colorS3_out: *mut c_short)>,
    pub Map_Point_getLabel: Option<unsafe extern "C" fn(skirmishAIId: c_int, pointId: c_int) -> *const c_char>,
    pub Map_getLines: Option<unsafe extern "C" fn(skirmishAIId: c_int, includeAllies: bool) -> c_int>,
    pub Map_Line_getFirstPosition: Option<unsafe extern "C" fn(skirmishAIId: c_int, lineId: c_int, return_posF3_out: *mut c_float)>,
    pub Map_Line_getSecondPosition: Option<unsafe extern "C" fn(skirmishAIId: c_int, lineId: c_int, return_posF3_out: *mut c_float)>,
    pub Map_Line_getColor: Option<unsafe extern "C" fn(skirmishAIId: c_int, lineId: c_int, return_colorS3_out: *mut c_short)>,
    pub Map_isPossibleToBuildAt: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, pos_posF3: *mut c_float, facing: c_int) -> bool>,
    pub Map_findClosestBuildSite: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitDefId: c_int, pos_posF3: *mut c_float, searchRadius: c_float, minDist: c_int, facing: c_int, return_posF3_out: *mut c_float)>,
    pub getFeatureDefs: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefIds: *mut c_int, featureDefIds_sizeMax: c_int) -> c_int>,
    pub FeatureDef_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> *const c_char>,
    pub FeatureDef_getDescription: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> *const c_char>,
    pub FeatureDef_getContainedResource: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int, resourceId: c_int) -> c_float>,
    pub FeatureDef_getMaxHealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_float>,
    pub FeatureDef_getReclaimTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_float>,
    pub FeatureDef_getMass: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_float>,
    pub FeatureDef_isUpright: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_getDrawType: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_int>,
    pub FeatureDef_getModelName: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> *const c_char>,
    pub FeatureDef_getResurrectable: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_int>,
    pub FeatureDef_getSmokeTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_int>,
    pub FeatureDef_isDestructable: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isReclaimable: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isAutoreclaimable: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isBlocking: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isBurnable: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isFloating: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isNoSelect: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_isGeoThermal: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> bool>,
    pub FeatureDef_getXSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_int>,
    pub FeatureDef_getZSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int) -> c_int>,
    pub FeatureDef_getCustomParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureDefId: c_int, keys: *mut *const c_char, values: *mut *const c_char) -> c_int>,
    pub getFeatures: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureIds: *mut c_int, featureIds_sizeMax: c_int) -> c_int>,
    pub getFeaturesIn: Option<unsafe extern "C" fn(skirmishAIId: c_int, pos_posF3: *mut c_float, radius: c_float, spherical: bool, featureIds: *mut c_int, featureIds_sizeMax: c_int) -> c_int>,
    pub Feature_getDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureId: c_int) -> c_int>,
    pub Feature_getHealth: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureId: c_int) -> c_float>,
    pub Feature_getReclaimLeft: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureId: c_int) -> c_float>,
    pub Feature_getPosition: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureId: c_int, return_posF3_out: *mut c_float)>,
    pub Feature_getRulesParamFloat: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, featureRulesParamName: *const c_char, defaultValue: c_float) -> c_float>,
    pub Feature_getRulesParamString: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, featureRulesParamName: *const c_char, defaultValue: *const c_char) -> *const c_char>,
    pub Feature_getResurrectDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureId: c_int) -> c_int>,
    pub Feature_getBuildingFacing: Option<unsafe extern "C" fn(skirmishAIId: c_int, featureId: c_int) -> c_short>,
    pub getWeaponDefs: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub getWeaponDefByName: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefName: *const c_char) -> c_int>,
    pub WeaponDef_getName: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> *const c_char>,
    pub WeaponDef_getType: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> *const c_char>,
    pub WeaponDef_getDescription: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> *const c_char>,
    pub WeaponDef_getRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getHeightMod: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getAccuracy: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getSprayAngle: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getMovingAccuracy: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getTargetMoveError: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getLeadLimit: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getLeadBonus: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getPredictBoost: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getNumDamageTypes: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub WeaponDef_Damage_getParalyzeDamageTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_Damage_getImpulseFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Damage_getImpulseBoost: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Damage_getCraterMult: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Damage_getCraterBoost: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Damage_getTypes: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int, types: *mut c_float, types_sizeMax: c_int) -> c_int>,
    pub WeaponDef_getAreaOfEffect: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_isNoSelfDamage: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getFireStarter: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getEdgeEffectiveness: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getSizeGrowth: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getCollisionSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getSalvoSize: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getSalvoDelay: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getReload: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getBeamTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_isBeamBurst: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isWaterBounce: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isGroundBounce: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getBounceRebound: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getBounceSlip: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getNumBounce: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getMaxAngle: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getUpTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getFlightTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getCost: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int, resourceId: c_int) -> c_float>,
    pub WeaponDef_getProjectilesPerShot: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_isTurret: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isOnlyForward: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isFixedLauncher: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isWaterWeapon: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isFireSubmersed: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isSubMissile: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isTracks: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isDropped: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isParalyzer: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isImpactOnly: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isNoAutoTarget: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isManualFire: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getInterceptor: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getTargetable: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_isStockpileable: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getCoverageRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getStockpileTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getIntensity: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getDuration: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getFalloffRate: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_isSoundTrigger: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isSelfExplode: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isGravityAffected: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getHighTrajectory: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getMyGravity: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_isNoExplode: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getStartVelocity: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getWeaponAcceleration: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getTurnRate: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getMaxVelocity: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getProjectileSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getExplosionSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getOnlyTargetCategory: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getWobble: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getDance: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getTrajectoryHeight: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_isLargeBeamLaser: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isShield: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isShieldRepulser: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isSmartShield: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isExteriorShield: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isVisibleShield: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isVisibleShieldRepulse: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getVisibleShieldHitFrames: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_Shield_getResourceUse: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int, resourceId: c_int) -> c_float>,
    pub WeaponDef_Shield_getRadius: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Shield_getForce: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Shield_getMaxSpeed: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Shield_getPower: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Shield_getPowerRegen: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Shield_getPowerRegenResource: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int, resourceId: c_int) -> c_float>,
    pub WeaponDef_Shield_getStartingPower: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_Shield_getRechargeDelay: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_Shield_getInterceptType: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_getInterceptedByShieldType: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_isAvoidFriendly: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isAvoidFeature: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isAvoidNeutral: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getTargetBorder: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getCylinderTargetting: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getMinIntensity: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getHeightBoostFactor: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getProximityPriority: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getCollisionFlags: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_int>,
    pub WeaponDef_isSweepFire: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_isAbleToAttackGround: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getCameraShake: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getDynDamageExp: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getDynDamageMin: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_getDynDamageRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> c_float>,
    pub WeaponDef_isDynDamageInverted: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int) -> bool>,
    pub WeaponDef_getCustomParams: Option<unsafe extern "C" fn(skirmishAIId: c_int, weaponDefId: c_int, keys: *mut *const c_char, values: *mut *const c_char) -> c_int>,
    pub Unit_Weapon_getDef: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponId: c_int) -> c_int>,
    pub Unit_Weapon_getReloadFrame: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponId: c_int) -> c_int>,
    pub Unit_Weapon_getReloadTime: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponId: c_int) -> c_int>,
    pub Unit_Weapon_getRange: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponId: c_int) -> c_float>,
    pub Unit_Weapon_isShieldEnabled: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponId: c_int) -> bool>,
    pub Unit_Weapon_getShieldPower: Option<unsafe extern "C" fn(skirmishAIId: c_int, unitId: c_int, weaponId: c_int) -> c_float>,
    pub Debug_GraphDrawer_isEnabled: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> bool>,
}

#[repr(C)]
#[derive(Copy, Clone)]
pub struct SSkirmishAILibrary {
    pub getLevelOfSupportFor: Option<unsafe extern "C" fn(aiShortName: *const c_char, aiVersion: *const c_char, engineVersionString: *const c_char, engineVersionNumber: c_int, aiInterfaceShortName: *const c_char, aiInterfaceVersion: *const c_char) -> LevelOfSupport>,
    pub init: Option<unsafe extern "C" fn(skirmishAIId: c_int, callback: *const SSkirmishAICallback) -> c_int>,
    pub release: Option<unsafe extern "C" fn(skirmishAIId: c_int) -> c_int>,
    pub handleEvent: Option<unsafe extern "C" fn(skirmishAIId: c_int, topicId: c_int, data: *const c_void) -> c_int>,
}
