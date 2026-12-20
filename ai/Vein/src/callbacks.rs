//! Native callback signatures from Recoil 2026.09.03's SSkirmishAICallback.h.
//! Resolve the engine's named exports on Windows so the build does not depend on
//! callback table slot offsets. The installed release exposes every callback used here.

use std::ffi::{c_char, c_void};
use std::ptr::null;

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetModuleHandleW(name: *const u16) -> *mut c_void;
    fn GetProcAddress(module: *mut c_void, name: *const c_char) -> *mut c_void;
}

macro_rules! callbacks {
    ($($field:ident: $signature:ty => $symbol:ident),+ $(,)?) => {
        pub struct Callbacks {
            $(pub $field: $signature,)+
        }

        impl Callbacks {
            pub fn from_engine() -> Result<Self, &'static str> {
                let engine = unsafe { GetModuleHandleW(null()) };
                if engine.is_null() {
                    return Err("could not locate the Recoil executable");
                }

                Ok(Self {
                    $($field: {
                        let symbol = concat!("skirmishAiCallback_", stringify!($symbol), "\0");
                        let address = unsafe { GetProcAddress(engine, symbol.as_ptr().cast()) };
                        if address.is_null() {
                            return Err(concat!("missing Recoil export skirmishAiCallback_", stringify!($symbol)));
                        }
                        // The signature follows Recoil's declaration of the named export.
                        unsafe { std::mem::transmute::<*mut c_void, $signature>(address) }
                    },)+
                })
            }
        }
    };
}

callbacks! {
    command: unsafe extern "C" fn(i32, i32, i32, i32, *mut c_void) -> i32 => Engine_handleCommand,
    sync_version: unsafe extern "C" fn(i32) -> *const c_char => Engine_Version_getSync,
    option: unsafe extern "C" fn(i32, *const c_char) -> *const c_char => SkirmishAI_OptionValues_getValueByKey,
    locate_config: unsafe extern "C" fn(i32, *mut c_char, i32, *const c_char, bool, bool, bool, bool) -> bool => DataDirs_locatePath,
    locate_data: unsafe extern "C" fn(i32, *mut c_char, i32, *const c_char, bool, bool, bool) -> bool => DataDirs_Roots_locatePath,
    log: unsafe extern "C" fn(i32, *const c_char) -> () => Log_log,
    my_ally: unsafe extern "C" fn(i32) -> i32 => Game_getMyAllyTeam,
    team_count: unsafe extern "C" fn(i32) -> i32 => Game_getTeams,
    team_ally: unsafe extern "C" fn(i32, i32) -> i32 => Game_getTeamAllyTeam,
    allied: unsafe extern "C" fn(i32, i32, i32) -> bool => Game_isAllied,
    setup_script: unsafe extern "C" fn(i32) -> *const c_char => Game_getSetupScript,
    rule: unsafe extern "C" fn(i32, *const c_char, f32) -> f32 => Game_getRulesParamFloat,
    resource: unsafe extern "C" fn(i32, *const c_char) -> i32 => getResourceByName,
    balance: unsafe extern "C" fn(i32, i32) -> f32 => Economy_getCurrent,
    income: unsafe extern "C" fn(i32, i32) -> f32 => Economy_getIncome,
    usage: unsafe extern "C" fn(i32, i32) -> f32 => Economy_getUsage,
    capacity: unsafe extern "C" fn(i32, i32) -> f32 => Economy_getStorage,
    def_by_name: unsafe extern "C" fn(i32, *const c_char) -> i32 => getUnitDefByName,
    def_name: unsafe extern "C" fn(i32, i32) -> *const c_char => UnitDef_getName,
    cost: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getCost,
    upkeep: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getUpkeep,
    resource_make: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getResourceMake,
    makes_resource: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getMakesResource,
    extracts: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getExtractsResource,
    wind_generator: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getWindResourceGenerator,
    tidal_generator: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getTidalResourceGenerator,
    storage: unsafe extern "C" fn(i32, i32, i32) -> f32 => UnitDef_getStorage,
    custom_params: unsafe extern "C" fn(i32, i32, *mut *const c_char, *mut *const c_char) -> i32 => UnitDef_getCustomParams,
    build_time: unsafe extern "C" fn(i32, i32) -> f32 => UnitDef_getBuildTime,
    speed: unsafe extern "C" fn(i32, i32) -> f32 => UnitDef_getSpeed,
    build_distance: unsafe extern "C" fn(i32, i32) -> f32 => UnitDef_getBuildDistance,
    build_speed: unsafe extern "C" fn(i32, i32) -> f32 => UnitDef_getBuildSpeed,
    builder: unsafe extern "C" fn(i32, i32) -> bool => UnitDef_isBuilder,
    build_options: unsafe extern "C" fn(i32, i32, *mut i32, i32) -> i32 => UnitDef_getBuildOptions,
    category: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_getCategory,
    armor_type: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_getArmorType,
    weapon_mounts: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_getWeaponMounts,
    mount_weapon: unsafe extern "C" fn(i32, i32, i32) -> i32 => UnitDef_WeaponMount_getWeaponDef,
    mount_targets: unsafe extern "C" fn(i32, i32, i32) -> i32 => UnitDef_WeaponMount_getOnlyTargetCategory,
    weapon_type: unsafe extern "C" fn(i32, i32) -> *const c_char => WeaponDef_getType,
    weapon_range: unsafe extern "C" fn(i32, i32) -> f32 => WeaponDef_getRange,
    weapon_trajectory: unsafe extern "C" fn(i32, i32) -> i32 => WeaponDef_getHighTrajectory,
    weapon_reload: unsafe extern "C" fn(i32, i32) -> f32 => WeaponDef_getReload,
    weapon_salvo: unsafe extern "C" fn(i32, i32) -> i32 => WeaponDef_getSalvoSize,
    weapon_projectiles: unsafe extern "C" fn(i32, i32) -> i32 => WeaponDef_getProjectilesPerShot,
    weapon_damage: unsafe extern "C" fn(i32, i32, *mut f32, i32) -> i32 => WeaponDef_Damage_getTypes,
    weapon_stockpile: unsafe extern "C" fn(i32, i32) -> bool => WeaponDef_isStockpileable,
    weapon_manual: unsafe extern "C" fn(i32, i32) -> bool => WeaponDef_isManualFire,
    weapon_interceptor: unsafe extern "C" fn(i32, i32) -> i32 => WeaponDef_getInterceptor,
    weapon_shield: unsafe extern "C" fn(i32, i32) -> bool => WeaponDef_isShield,
    def_x: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_getXSize,
    def_z: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_getZSize,
    flies: unsafe extern "C" fn(i32, i32) -> bool => UnitDef_isAbleToFly,
    has_move_data: unsafe extern "C" fn(i32, i32) -> bool => UnitDef_isMoveDataAvailable,
    move_x: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_MoveData_getXSize,
    move_z: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_MoveData_getZSize,
    movement_class: unsafe extern "C" fn(i32, i32) -> i32 => UnitDef_MoveData_getSpeedModClass,
    movement_name: unsafe extern "C" fn(i32, i32) -> *const c_char => UnitDef_MoveData_getName,
    max_slope: unsafe extern "C" fn(i32, i32) -> f32 => UnitDef_MoveData_getMaxSlope,
    max_depth: unsafe extern "C" fn(i32, i32) -> f32 => UnitDef_MoveData_getDepth,
    enemies: unsafe extern "C" fn(i32, *mut i32, i32) -> i32 => getEnemyUnitsInRadarAndLos,
    visible_enemies: unsafe extern "C" fn(i32, *mut i32, i32) -> i32 => getEnemyUnits,
    friendlies: unsafe extern "C" fn(i32, *mut i32, i32) -> i32 => getFriendlyUnits,
    team: unsafe extern "C" fn(i32, *mut i32, i32) -> i32 => getTeamUnits,
    unit_def: unsafe extern "C" fn(i32, i32) -> i32 => Unit_getDef,
    facing: unsafe extern "C" fn(i32, i32) -> i32 => Unit_getBuildingFacing,
    features: unsafe extern "C" fn(i32, *mut f32, f32, bool, *mut i32, i32) -> i32 => getFeaturesIn,
    feature_def: unsafe extern "C" fn(i32, i32) -> i32 => Feature_getDef,
    can_reclaim: unsafe extern "C" fn(i32, i32) -> bool => UnitDef_isAbleToReclaim,
    reclaimable: unsafe extern "C" fn(i32, i32) -> bool => FeatureDef_isReclaimable,
    feature_metal: unsafe extern "C" fn(i32, i32, i32) -> f32 => FeatureDef_getContainedResource,
    reclaim_left: unsafe extern "C" fn(i32, i32) -> f32 => Feature_getReclaimLeft,
    feature_blocks: unsafe extern "C" fn(i32, i32) -> bool => FeatureDef_isBlocking,
    feature_x: unsafe extern "C" fn(i32, i32) -> i32 => FeatureDef_getXSize,
    feature_z: unsafe extern "C" fn(i32, i32) -> i32 => FeatureDef_getZSize,
    feature_position: unsafe extern "C" fn(i32, i32, *mut f32) -> () => Feature_getPosition,
    feature_facing: unsafe extern "C" fn(i32, i32) -> i16 => Feature_getBuildingFacing,
    commands: unsafe extern "C" fn(i32, i32) -> i32 => Unit_getCurrentCommands,
    command_id: unsafe extern "C" fn(i32, i32, i32) -> i32 => Unit_CurrentCommand_getId,
    command_params: unsafe extern "C" fn(i32, i32, i32, *mut f32, i32) -> i32 => Unit_CurrentCommand_getParams,
    health: unsafe extern "C" fn(i32, i32) -> f32 => Unit_getHealth,
    max_health: unsafe extern "C" fn(i32, i32) -> f32 => Unit_getMaxHealth,
    build_progress: unsafe extern "C" fn(i32, i32) -> f32 => Unit_getBuildProgress,
    position: unsafe extern "C" fn(i32, i32, *mut f32) -> () => Unit_getPos,
    velocity: unsafe extern "C" fn(i32, i32, *mut f32) -> () => Unit_getVel,
    unfinished: unsafe extern "C" fn(i32, i32) -> bool => Unit_isBeingBuilt,
    map_width: unsafe extern "C" fn(i32) -> i32 => Map_getWidth,
    map_hash: unsafe extern "C" fn(i32) -> i32 => Map_getHash,
    game_hash: unsafe extern "C" fn(i32) -> i32 => Mod_getHash,
    map_height: unsafe extern "C" fn(i32) -> i32 => Map_getHeight,
    los_level: unsafe extern "C" fn(i32) -> i32 => Mod_getLosMipLevel,
    los_map: unsafe extern "C" fn(i32, *mut i32, i32) -> i32 => Map_getLosMap,
    height_map: unsafe extern "C" fn(i32, *mut f32, i32) -> i32 => Map_getHeightMap,
    slope_map: unsafe extern "C" fn(i32, *mut f32, i32) -> i32 => Map_getSlopeMap,
    resource_spots: unsafe extern "C" fn(i32, i32, *mut f32, i32) -> i32 => Map_getResourceMapSpotsPositions,
    resource_cells: unsafe extern "C" fn(i32, i32, *mut i16, i32) -> i32 => Map_getResourceMapRaw,
    resource_scale: unsafe extern "C" fn(i32, i32) -> f32 => Map_getMaxResource,
    elevation: unsafe extern "C" fn(i32, f32, f32) -> f32 => Map_getElevationAt,
    extractor_radius: unsafe extern "C" fn(i32, i32) -> f32 => Map_getExtractorRadius,
    min_wind: unsafe extern "C" fn(i32) -> f32 => Map_getMinWind,
    max_wind: unsafe extern "C" fn(i32) -> f32 => Map_getMaxWind,
    tide: unsafe extern "C" fn(i32) -> f32 => Map_getTidalStrength,
    can_build: unsafe extern "C" fn(i32, i32, *mut f32, i32) -> bool => Map_isPossibleToBuildAt,
    build_site: unsafe extern "C" fn(i32, i32, *mut f32, f32, i32, i32, *mut f32) -> () => Map_findClosestBuildSite,
}
